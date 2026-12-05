"""Read HomeOn relay states over a local PJON ThroughSerial bus."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
import logging
from pathlib import Path
from threading import Lock
import time
from zlib import crc32

import serial
from serial.tools import list_ports

CONF_SERIAL_PORT = "serial_port"
LOCAL_ADDRESS = 253
LEGACY_REPLY_ADDRESS = 1
BAUD_RATE = 9600
START, END, ESCAPE = 0x95, 0xEA, 0xBB
SPECIAL = {START, END, ESCAPE}
SENDER = 0x02
ACK = 0x04
CRC32 = 0x20
PACKET_ID = 0x80
QUERY_STATE = 0x03
SET_OUT = 0x04
IS_OUT = 0x06
IS_POSITION = 0x07
IS_BUTTON = 0x08
LEGACY_ACK = b"\x06"

_LOGGER = logging.getLogger(__name__)


@dataclass
class ModuleState:
    outputs: dict[int, bool] = field(default_factory=dict)
    positions: dict[int, int] = field(default_factory=dict)

    @property
    def blind_channels(self) -> tuple[int, ...]:
        """Identify the three-channel blind modules used on this bus."""
        if not self.outputs and self.positions.keys() == {0, 1, 2}:
            return (0, 1, 2)
        return ()


def serial_ports() -> dict[str, str]:
    """List local USB serial ports, preferring stable names."""
    aliases = {
        str(path.resolve()): str(path)
        for path in sorted(Path("/dev/serial/by-id").glob("*"))
        if path.exists()
    }
    ports = {path: path for path in aliases.values()}
    for port in list_ports.comports():
        if port.vid is not None and port.device not in aliases:
            ports[port.device] = f"{port.device} ({port.description})"
    return ports


def _crc8(data: bytes) -> int:
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            low_bit = crc & 1
            crc >>= 1
            if low_bit:
                crc ^= 0x97
    return crc


def _frame(packet: bytes) -> bytes:
    frame = bytearray([START])
    for byte in packet:
        if byte in SPECIAL:
            frame.extend((ESCAPE, byte ^ ESCAPE))
        else:
            frame.append(byte)
    frame.append(END)
    return bytes(frame)


def _request(module: int, payload: bytes) -> bytes:
    header = bytes((module, SENDER | ACK, 6 + len(payload)))
    packet = header + bytes((_crc8(header), LOCAL_ADDRESS)) + payload
    return _frame(packet + bytes((_crc8(packet),)))


class _FrameReader:
    def __init__(self) -> None:
        self.packet: bytearray | None = None
        self.escaped = False

    def feed(self, byte: int) -> bytes | None:
        if byte == START:
            self.packet = bytearray()
            self.escaped = False
        elif self.packet is None:
            return None
        elif self.escaped:
            self.escaped = False
            if byte ^ ESCAPE not in SPECIAL:
                self.packet = None
            else:
                self.packet.append(byte ^ ESCAPE)
        elif byte == ESCAPE:
            self.escaped = True
        elif byte == END:
            packet = bytes(self.packet)
            self.packet = None
            return packet
        else:
            self.packet.append(byte)
        if self.packet is not None and len(self.packet) > 255:
            self.packet = None
        return None


def _payload(packet: bytes, module: int) -> bytes | None:
    if len(packet) < 7 or packet[0] not in (LOCAL_ADDRESS, LEGACY_REPLY_ADDRESS) or packet[2] != len(packet):
        return None
    header = packet[1]
    if header & ~(SENDER | ACK | CRC32 | PACKET_ID) or not header & SENDER:
        return None
    if packet[3] != _crc8(packet[:3]) or packet[4] != module:
        return None
    start = 7 if header & PACKET_ID else 5
    if header & CRC32:
        if len(packet) <= start + 4 or int.from_bytes(packet[-4:], "big") != crc32(packet[:-4]):
            return None
        return packet[start:-4]
    if len(packet) <= start + 1 or len(packet) > 15 or packet[-1] != _crc8(packet[:-1]):
        return None
    return packet[start:-1]


class SerialBus:
    """Share one USB handle and frame parser between polling and event reception."""

    def __init__(self, port: str, modules: tuple[int, ...], on_input=None):
        self.port = port
        self.modules = frozenset(modules)
        self.on_input = on_input
        self._adapter = None
        self._closed = False
        self._lock = Lock()
        self._reader = _FrameReader()
        self._last_event_packet: dict[int, tuple[bytes, float]] = {}

    @contextmanager
    def connection(self):
        with self._lock:
            if self._closed:
                raise OSError("The RS485 bus has been closed")
            if self._adapter is None:
                self._adapter = serial.Serial(
                    self.port, BAUD_RATE, timeout=0.05, write_timeout=1, exclusive=True
                )
                self._reader = _FrameReader()
            try:
                yield self._adapter
            except OSError:
                self._close_adapter()
                raise

    def _close_adapter(self) -> None:
        if self._adapter is not None:
            self._adapter.close()
            self._adapter = None

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._close_adapter()

    def read_states(self, modules: tuple[int, ...]) -> dict[int, ModuleState]:
        """Retry one read-only poll after reopening a silent bus."""
        states = read_serial_states(self.port, modules, bus=self)
        if states:
            return states
        _LOGGER.debug("RS485 returned no states; reopening the serial port for one retry")
        with self._lock:
            self._close_adapter()
        time.sleep(0.25)
        return read_serial_states(self.port, modules, bus=self)

    def feed(self, adapter, byte: int) -> tuple[int, bytes] | None:
        packet = self._reader.feed(byte)
        if packet is None or len(packet) < 7 or packet[4] not in self.modules:
            return None
        module = packet[4]
        payload = _payload(packet, module)
        if payload is None:
            return None
        if packet[1] & ACK:
            adapter.write(LEGACY_ACK)
        if self.on_input is not None and len(payload) % 3 == 0:
            previous = self._last_event_packet.get(module)
            now = time.monotonic()
            if packet[1] & PACKET_ID and previous and previous[0] == packet and now - previous[1] < 2:
                return module, payload
            for index in range(0, len(payload), 3):
                opcode, channel, value = payload[index:index + 3]
                if opcode == IS_BUTTON and channel < 6:
                    if packet[1] & PACKET_ID:
                        self._last_event_packet[module] = (packet, now)
                    self.on_input(module, channel, value)
        return module, payload

    def wait_for_ack(self, adapter) -> bool:
        deadline = time.monotonic() + 0.15
        while time.monotonic() < deadline:
            byte = adapter.read(1)
            if byte:
                if byte == LEGACY_ACK and self._reader.packet is None:
                    return True
                self.feed(adapter, byte[0])
        return False

    def listen(self) -> None:
        with self.connection() as adapter:
            deadline = time.monotonic() + 0.12
            while time.monotonic() < deadline:
                byte = adapter.read(1)
                if byte:
                    self.feed(adapter, byte[0])


def send_blind_command(port: str, module: int, channel: int, command: int, bus=None) -> None:
    owned = bus is None
    bus = bus or SerialBus(port, (module,))
    try:
        with bus.connection() as adapter:
            adapter.write(_request(module, bytes((SET_OUT, channel, command))))
            if not bus.wait_for_ack(adapter):
                raise TimeoutError("No PJON acknowledgement")
    finally:
        if owned:
            bus.close()


def read_serial_states(
    port: str,
    modules: tuple[int, ...],
    report_setup_failure: bool = False,
    *,
    output_command: tuple[int, bool] | None = None,
    bus: SerialBus | None = None,
) -> dict[int, ModuleState]:
    """Read configured modules using address 253 and an exclusive serial port."""
    if output_command is not None and len(modules) != 1:
        raise ValueError("An output command requires exactly one module")
    results = {}
    diagnostics = []
    queried_modules = set()
    owned = bus is None
    bus = bus or SerialBus(port, modules)
    try:
        with bus.connection() as adapter:
            for module in modules:
                if output_command is not None:
                    channel, enabled = output_command
                    adapter.write(_request(module, bytes((SET_OUT, channel, int(enabled)))))
                    bus.wait_for_ack(adapter)
                request = _request(module, bytes((QUERY_STATE,)))
                adapter.write(request)
                queried_modules.add(module)
                deadline = time.monotonic() + 0.6
                received = bytearray()
                received_count = valid_packets = 0
                while time.monotonic() < deadline:
                    byte = adapter.read(1)
                    if not byte:
                        continue
                    received_count += 1
                    if len(received) < 48:
                        received.extend(byte)
                    decoded = bus.feed(adapter, byte[0])
                    if decoded is None:
                        continue
                    sender, payload = decoded
                    if sender not in queried_modules:
                        continue
                    if sender == module:
                        valid_packets += 1
                    if len(payload) % 3:
                        continue
                    for index in range(0, len(payload), 3):
                        opcode, channel, value = payload[index:index + 3]
                        if opcode == IS_OUT and value in (0, 1):
                            results.setdefault(sender, ModuleState()).outputs[channel] = bool(value)
                        elif opcode == IS_POSITION and value <= 100:
                            results.setdefault(sender, ModuleState()).positions[channel] = value
                diagnostics.append(
                    f"module={module} TX={request.hex()} RX={received.hex() or '-'} "
                    f"bytes={received_count} valid_frames={valid_packets}"
                )
    finally:
        if owned:
            bus.close()
    if report_setup_failure and not results:
        _LOGGER.warning("USB–RS485 setup did not read I/O states: %s", "; ".join(diagnostics))
    else:
        _LOGGER.debug("USB–RS485 poll: %s", "; ".join(diagnostics))
    return results
