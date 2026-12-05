"""Read relay states from HomeOn Server in direct PJON mode."""

from __future__ import annotations

import asyncio
import json

CONF_RS485_MODULES = "rs485_modules"
DEFAULT_RS485_PORT = 9080


def parse_modules(value: str) -> tuple[int, ...]:
    """Parse a comma-separated list of explicit PJON module addresses."""
    if not value.strip():
        return ()
    modules = tuple(dict.fromkeys(int(item.strip()) for item in value.split(",")))
    if len(modules) > 32 or any(not 1 <= address <= 254 for address in modules):
        raise ValueError("Expected up to 32 module addresses between 1 and 254")
    return modules


async def async_read_outputs(
    host: str, port: int, modules: tuple[int, ...]
) -> dict[int, dict[int, bool]]:
    """Send read-only requests and collect asynchronous is_out messages."""
    async with asyncio.timeout(3):
        reader, writer = await asyncio.open_connection(host, port, limit=8192)

    outputs: dict[int, dict[int, bool]] = {}
    try:
        async with asyncio.timeout(8):
            for request_id, module in enumerate(modules, 1):
                request = {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "method": "query_state",
                    "params": {"device": module},
                }
                writer.write((json.dumps(request) + "\n").encode())
                await writer.drain()
                await asyncio.sleep(0.1)

            while line := await reader.readline():
                try:
                    message = json.loads(line)
                except (ValueError, UnicodeError):
                    continue
                if not isinstance(message, dict) or message.get("method") != "is_out":
                    continue
                params = message.get("params")
                if not isinstance(params, dict):
                    continue
                device, channel, value = (
                    params.get("device"), params.get("port"), params.get("value")
                )
                if (
                    type(device) is int and device in modules
                    and type(channel) is int and 0 <= channel <= 255
                    and type(value) is int and value in (0, 1)
                ):
                    outputs.setdefault(device, {})[channel] = bool(value)
    except TimeoutError:
        # HomeOn Server leaves the connection open after sending notifications.
        pass
    finally:
        writer.close()
        try:
            async with asyncio.timeout(1):
                await writer.wait_closed()
        except (OSError, TimeoutError):
            pass
    return outputs
