"""Verify direct PJON polling through a Linux serial pseudoterminal."""

import concurrent.futures
import importlib.util
import os
from pathlib import Path
import pty
import select
import unittest
from zlib import crc32

SOURCE = Path(__file__).resolve().parents[1] / "custom_components/homeon/pjon_serial.py"
SPEC = importlib.util.spec_from_file_location("homeon_pjon_serial", SOURCE)
pjon = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(pjon)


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
            os.write(master, pjon._frame(damaged) + pjon._frame(response))
            self.assertTrue(select.select([master], [], [], 2)[0])
            tail = response[-1]
            self.assertEqual(os.read(master, 1), bytes((tail - 1 if tail in pjon.SPECIAL else tail,)))

        with concurrent.futures.ThreadPoolExecutor() as executor:
            remote = executor.submit(controller)
            outputs = pjon.read_serial_outputs(os.ttyname(slave), (6,))
            remote.result(timeout=3)
        self.assertEqual(outputs, {6: {0x95: True, 0: False}})
