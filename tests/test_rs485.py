"""Regression tests for the HomeOn Server read-only protocol."""

import asyncio
import importlib.util
import json
from pathlib import Path
import unittest

SOURCE = Path(__file__).resolve().parents[1] / "custom_components/homeon/rs485.py"
SPEC = importlib.util.spec_from_file_location("homeon_rs485", SOURCE)
rs485 = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(rs485)


class RS485Tests(unittest.IsolatedAsyncioTestCase):
    def test_module_addresses(self):
        self.assertEqual(rs485.parse_modules("6, 8, 6, 9"), (6, 8, 9))
        self.assertEqual(rs485.parse_modules(""), ())
        for invalid in ("0", "255", "6,", "A"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                rs485.parse_modules(invalid)

    async def test_queries_modules_and_collects_only_valid_output_states(self):
        requests = []

        async def respond(reader, writer):
            try:
                for _ in range(3):
                    requests.append(json.loads(await reader.readline()))

                # The server sends notifications with their own IDs, which
                # need not match IDs or order of the requests.
                writer.write(b"invalid JSON\n")
                for device, port, value in ((9, 0, 1), (6, 0, 0), (6, 1, 1), (9, 1, 2), (7, 0, 1)):
                    update = {
                        "id": 20,
                        "jsonrpc": "2.0",
                        "method": "is_out",
                        "params": {"device": device, "port": port, "value": value},
                    }
                    payload = (json.dumps(update) + "\n").encode()
                    writer.write(payload[:10])
                    await writer.drain()
                    writer.write(payload[10:])
                await writer.drain()
            finally:
                writer.close()
                await writer.wait_closed()

        async with await asyncio.start_server(respond, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            outputs = await rs485.async_read_outputs("127.0.0.1", port, (6, 8, 9))

        self.assertEqual(
            requests,
            [
                {"id": index, "jsonrpc": "2.0", "method": "query_state", "params": {"device": device}}
                for index, device in enumerate((6, 8, 9), 1)
            ],
        )
        self.assertEqual(outputs, {6: {0: False, 1: True}, 9: {0: True}})
