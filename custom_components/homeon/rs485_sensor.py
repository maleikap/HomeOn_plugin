"""Read-only HomeOn RS485 module sensors."""

import asyncio
from datetime import timedelta
from functools import partial
import logging

from homeassistant.components.sensor import SensorEntity
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
    UpdateFailed,
)

from .const import CONF_HOST, CONF_PORT, DOMAIN, OutputValue
from .pjon_serial import CONF_SERIAL_PORT, ModuleState, read_serial_states, send_blind_command
from .rs485 import CONF_RS485_MODULES, async_read_outputs

_LOGGER = logging.getLogger(__name__)


class HomeOnRS485Coordinator(DataUpdateCoordinator[dict[int, ModuleState]]):
    """Poll HomeOn Server independently of the WebSocket client."""

    def __init__(self, hass, entry):
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name="HomeOn RS485",
            update_interval=timedelta(seconds=30),
        )
        self.serial_port = entry.data.get(CONF_SERIAL_PORT)
        self.host = entry.data.get(CONF_HOST)
        self.port = entry.data.get(CONF_PORT)
        self.endpoint = (
            f"usb:{self.serial_port}" if self.serial_port
            else f"{self.host.lower()}:{self.port}"
        )
        self.modules = tuple(entry.data[CONF_RS485_MODULES])
        self._serial_lock = asyncio.Lock()

    async def _async_update_data(self) -> dict[int, ModuleState]:
        try:
            if self.serial_port:
                async with self._serial_lock:
                    return await self.hass.async_add_executor_job(
                        read_serial_states, self.serial_port, self.modules
                    )
            outputs = await async_read_outputs(self.host, self.port, self.modules)
            return {module: ModuleState(outputs=ports) for module, ports in outputs.items()}
        except (OSError, ValueError, TimeoutError) as err:
            raise UpdateFailed(f"HomeOn RS485 {self.endpoint}: {err}") from err


    async def async_set_output(self, module: int, channel: int, enabled: bool) -> None:
        """Send an explicit output command and verify the result by reading the module."""
        async with self._serial_lock:
            data = self.data or {}
            state = data.get(module)
            if not self.serial_port or not self.last_update_success or state is None or channel not in state.outputs:
                raise HomeAssistantError("The RS485 output is unavailable")
            if state.outputs[channel] == enabled:
                return
            try:
                response = await self.hass.async_add_executor_job(
                    partial(
                        read_serial_states,
                        self.serial_port,
                        (module,),
                        output_command=(channel, enabled),
                    )
                )
            except (OSError, ValueError, TimeoutError) as err:
                raise HomeAssistantError(f"Unable to send RS485 output command: {err}") from err

            confirmed = {**data}
            if module in response:
                confirmed[module] = response[module]
            else:
                confirmed.pop(module, None)
            self.async_set_updated_data(confirmed)
            if module not in response or response[module].outputs.get(channel) is not enabled:
                raise HomeAssistantError(
                    f"RS485 module {module} did not confirm the requested state of output {channel}"
                )


    async def async_move_blind(self, module: int, channel: int, command: int) -> None:
        """Use the blind firmware's native up, down and stop commands."""
        if command not in (OutputValue.UP, OutputValue.DOWN, OutputValue.STOP):
            raise HomeAssistantError("Invalid RS485 blind command")
        async with self._serial_lock:
            state = (self.data or {}).get(module)
            if (
                not self.serial_port or not self.last_update_success
                or state is None or channel not in state.blind_channels
            ):
                raise HomeAssistantError("The RS485 blind is unavailable")
            try:
                await self.hass.async_add_executor_job(
                    send_blind_command, self.serial_port, module, channel, command
                )
            except (OSError, ValueError, TimeoutError) as err:
                raise HomeAssistantError(f"Unable to confirm delivery of RS485 blind command: {err}") from err


class HomeOnRS485Module(CoordinatorEntity, SensorEntity):
    """Expose the module's active output count and per-port states."""

    _attr_icon = "mdi:electric-switch"
    _attr_has_entity_name = True
    @property
    def name(self) -> str:
        return "I/O states" if self.coordinator.serial_port else "Relay outputs"

    def __init__(self, coordinator, module):
        super().__init__(coordinator)
        self._module = module
        address = f"rs485:{coordinator.endpoint}:{module}"
        self._attr_unique_id = address
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, address)},
            manufacturer="HomeOn",
            model="PJON controller",
            name=f"HomeOn RS485 {module}",
        )

    @property
    def available(self) -> bool:
        return super().available and self._module in (self.coordinator.data or {})

    @property
    def native_value(self) -> int | None:
        if not self.available:
            return None
        state = self.coordinator.data[self._module]
        if self.coordinator.serial_port:
            return len(state.outputs) + len(state.inputs)
        return sum(state.outputs.values())

    @property
    def extra_state_attributes(self) -> dict:
        if not self.available:
            return {}
        state = self.coordinator.data[self._module]
        attributes = {"outputs": {str(port): value for port, value in sorted(state.outputs.items())}}
        if self.coordinator.serial_port:
            attributes["inputs"] = {str(port): value for port, value in sorted(state.inputs.items())}
        return attributes
