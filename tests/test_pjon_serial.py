"""Verify direct PJON polling through a Linux serial pseudoterminal."""

import concurrent.futures
import importlib.util
import os
from pathlib import Path
import pty
import select
import sys
import unittest
from zlib import crc32

SOURCE = Path(__file__).resolve().parents[1] / "custom_components/homeon/pjon_serial.py"
SPEC = importlib.util.spec_from_file_location("homeon_pjon_serial", SOURCE)
pjon = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = pjon
SPEC.loader.exec_module(pjon)


def legacy_position_reply(module):
    header = bytes((1, 0xA6, 14))
    body = header + bytes((pjon._crc8(header), module, 0x12, 0x34, 7, 17, 1))
    return body + crc32(body).to_bytes(4, "big")


class PJONSerialTests(unittest.TestCase):
    def test_request_and_response_use_address_253(self):
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)

        def controller():
            request = bytearray()
            while not request.endswith(b"\xea"):
                if not select.select([master], [], [], 2)[0]:
                    self.fail("No PJON request on the serial port")
                request.extend(os.read(master, 64))
            parser = pjon._FrameReader()
            for byte in request:
                packet = parser.feed(byte)
            self.assertEqual(packet[:3], bytes((6, 0x06, 7)))
            self.assertEqual(packet[4:6], bytes((253, 0x03)))
            self.assertEqual(pjon._crc8(packet), 0)

            header = bytes((253, 0x26, 15))
            response = header + bytes((pjon._crc8(header), 6, 6, 0x95, 1, 6, 0, 0))
            response += crc32(response).to_bytes(4, "big")
            damaged = response[:-1] + bytes((response[-1] ^ 1,))
            legacy_reply = pjon._frame(legacy_position_reply(6))
            os.write(master, pjon._frame(damaged) + pjon._frame(response) + legacy_reply)
            self.assertTrue(select.select([master], [], [], 2)[0])
            for _ in range(2):
                self.assertTrue(select.select([master], [], [], 2)[0])
                self.assertEqual(os.read(master, 1), b"\x06")

        with concurrent.futures.ThreadPoolExecutor() as executor:
            remote = executor.submit(controller)
            outputs = pjon.read_serial_states(os.ttyname(slave), (6,))
            remote.result(timeout=3)
        self.assertEqual(outputs, {6: pjon.ModuleState(outputs={0x95: True, 0: False}, positions={17: 1})})

    def test_reply_with_legacy_destination_and_packet_id(self):
        raw = legacy_position_reply(6)
        self.assertEqual(pjon._payload(raw, 6), bytes((7, 17, 1)))
        self.assertIsNone(pjon._payload(raw, 8))

    def test_set_output_sends_explicit_value_and_queries_state(self):
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)

        def read_packet():
            parser = pjon._FrameReader()
            while select.select([master], [], [], 2)[0]:
                packet = parser.feed(os.read(master, 1)[0])
                if packet is not None:
                    return packet
            self.fail("No PJON packet on the serial port")

        def controller():
            command = read_packet()
            self.assertEqual(command[:3], bytes((6, 6, 9)))
            self.assertEqual(command[4:-1], bytes((253, 4, 2, 1)))
            self.assertEqual(pjon._crc8(command), 0)
            os.write(master, b"\x06")
            query = read_packet()
            self.assertEqual(query[4:-1], bytes((253, 3)))
            header = bytes((253, 6, 9))
            response = header + bytes((pjon._crc8(header), 6, 6, 2, 1))
            os.write(master, pjon._frame(response + bytes((pjon._crc8(response),))))
            self.assertTrue(select.select([master], [], [], 2)[0])
            self.assertEqual(os.read(master, 1), b"\x06")

        with concurrent.futures.ThreadPoolExecutor() as executor:
            remote = executor.submit(controller)
            states = pjon.read_serial_states(
                os.ttyname(slave), (6,), output_command=(2, True)
            )
            remote.result(timeout=3)
        self.assertEqual(states[6].outputs, {2: True})

    def test_blind_channels_require_exact_position_pattern(self):
        self.assertEqual(pjon.ModuleState(positions={0: 0, 1: 0, 2: 0}).blind_channels, (0, 1, 2))
        self.assertEqual(pjon.ModuleState(outputs={0: False, 1: False, 2: False}).blind_channels, ())
        self.assertEqual(pjon.ModuleState(positions={0: 0, 2: 0, 3: 0}).blind_channels, ())

    def test_blind_commands_use_native_values(self):
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)

        def controller():
            for direction in (2, 4, 3):
                parser = pjon._FrameReader()
                while select.select([master], [], [], 2)[0]:
                    packet = parser.feed(os.read(master, 1)[0])
                    if packet is not None:
                        break
                else:
                    self.fail("No PJON blind command")
                self.assertEqual(packet[0], 5)
                self.assertEqual(packet[4:-1], bytes((253, 4, 2, direction)))
                self.assertEqual(pjon._crc8(packet), 0)
                os.write(master, b"\x06")

        with concurrent.futures.ThreadPoolExecutor() as executor:
            remote = executor.submit(controller)
            for direction in (2, 4, 3):
                pjon.send_blind_command(os.ttyname(slave), 5, 2, direction)
            remote.result(timeout=3)

    def test_idle_listener_reports_buttons_and_acks_retransmission(self):
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        events = []
        bus = pjon.SerialBus(os.ttyname(slave), (6,), lambda *event: events.append(event))
        self.addCleanup(bus.close)
        header = bytes((1, 0xA6, 14))
        payload = header + bytes((pjon._crc8(header), 6, 0x12, 0x34, 8, 5, 1))
        frame = pjon._frame(payload + crc32(payload).to_bytes(4, "big"))
        with bus.connection():
            os.write(master, frame + frame)
        bus.listen()
        self.assertEqual(os.read(master, 2), b"\x06\x06")
        self.assertEqual(events, [(6, 5, 1)])
