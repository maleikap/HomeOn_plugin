"""Config flow for the HomeOn integration."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResult

from .api import HomeOnAPI, HomeOnConnectionError
from .const import CONF_HOST, CONF_PORT, DEFAULT_HOST, DEFAULT_PORT, DOMAIN
from .pjon_serial import CONF_SERIAL_PORT, LOCAL_ADDRESS, read_serial_outputs, serial_ports
from .rs485 import (
    CONF_RS485_MODULES,
    DEFAULT_RS485_PORT,
    async_read_outputs,
    parse_modules,
)


class HomeOnConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for HomeOn."""

    VERSION = 1

    async def async_step_user(self, user_input=None) -> FlowResult:
        """Choose the HomeOn transport."""
        return self.async_show_menu(
            step_id="user", menu_options=["rs485_usb", "websocket", "rs485"]
        )

    async def async_step_websocket(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Handle the initial setup step."""
        errors: dict[str, str] = {}

        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            port = user_input[CONF_PORT]
            unique_id = f"{host.lower()}:{port}"
            await self.async_set_unique_id(unique_id)
            self._abort_if_unique_id_configured(
                updates={CONF_HOST: host, CONF_PORT: port}
            )

            api = HomeOnAPI(self.hass, host, port)
            try:
                await api.async_test_connection()
            except HomeOnConnectionError:
                errors["base"] = "cannot_connect"
            else:
                return self.async_create_entry(
                    title=f"HomeOn ({host})",
                    data={CONF_HOST: host, CONF_PORT: port},
                )

        schema = vol.Schema(
            {
                vol.Required(
                    CONF_HOST,
                    default=(user_input or {}).get(CONF_HOST, DEFAULT_HOST),
                ): str,
                vol.Required(
                    CONF_PORT,
                    default=(user_input or {}).get(CONF_PORT, DEFAULT_PORT),
                ): vol.All(vol.Coerce(int), vol.Range(min=1, max=65535)),
            }
        )
        return self.async_show_form(
            step_id="websocket", data_schema=schema, errors=errors
        )

    async def async_step_rs485(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Configure the HomeOn Server TCP gateway for USB–RS485."""
        errors: dict[str, str] = {}
        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            port = user_input[CONF_PORT]
            try:
                modules = parse_modules(user_input[CONF_RS485_MODULES])
            except ValueError:
                modules = ()
            if not modules:
                errors[CONF_RS485_MODULES] = "invalid_rs485_modules"
            if not host:
                errors[CONF_HOST] = "invalid_host"

            if not errors:
                await self.async_set_unique_id(f"rs485:{host.lower()}:{port}")
                self._abort_if_unique_id_configured()
                try:
                    outputs = await async_read_outputs(host, port, modules)
                except (OSError, ValueError, TimeoutError):
                    errors["base"] = "cannot_connect"
                else:
                    if outputs:
                        return self.async_create_entry(
                            title=f"HomeOn RS485 ({host})",
                            data={
                                CONF_HOST: host,
                                CONF_PORT: port,
                                CONF_RS485_MODULES: list(modules),
                            },
                        )
                    errors["base"] = "no_rs485_outputs"

        values = user_input or {}
        schema = vol.Schema(
            {
                vol.Required(CONF_HOST, default=values.get(CONF_HOST, DEFAULT_HOST)): str,
                vol.Required(
                    CONF_PORT, default=values.get(CONF_PORT, DEFAULT_RS485_PORT)
                ): vol.All(vol.Coerce(int), vol.Range(min=1, max=65535)),
                vol.Required(CONF_RS485_MODULES, default=values.get(CONF_RS485_MODULES, "")): str,
            }
        )
        return self.async_show_form(step_id="rs485", data_schema=schema, errors=errors)

    async def async_step_rs485_usb(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Choose a local USB adapter connected to the direct PJON bus."""
        ports = await self.hass.async_add_executor_job(serial_ports)
        if not ports:
            return self.async_abort(reason="no_serial_ports")

        errors: dict[str, str] = {}
        values = user_input or {}
        if user_input is not None:
            port = user_input[CONF_SERIAL_PORT]
            try:
                modules = parse_modules(user_input[CONF_RS485_MODULES])
            except ValueError:
                modules = ()
            if not modules or LOCAL_ADDRESS in modules:
                errors[CONF_RS485_MODULES] = "invalid_serial_modules"
            elif port not in ports:
                errors[CONF_SERIAL_PORT] = "serial_port_unavailable"
            else:
                await self.async_set_unique_id(f"rs485-usb:{port}")
                self._abort_if_unique_id_configured()
                try:
                    outputs = await self.hass.async_add_executor_job(
                        read_serial_outputs, port, modules, True
                    )
                except OSError:
                    errors["base"] = "serial_port_unavailable"
                else:
                    if outputs:
                        return self.async_create_entry(
                            title="HomeOn USB–RS485",
                            data={CONF_SERIAL_PORT: port, CONF_RS485_MODULES: list(modules)},
                        )
                    errors["base"] = "no_rs485_outputs"

        schema = vol.Schema(
            {
                vol.Required(
                    CONF_SERIAL_PORT,
                    default=values.get(CONF_SERIAL_PORT, next(iter(ports))),
                ): vol.In(ports),
                vol.Required(
                    CONF_RS485_MODULES, default=values.get(CONF_RS485_MODULES, "")
                ): str,
            }
        )
        return self.async_show_form(step_id="rs485_usb", data_schema=schema, errors=errors)
