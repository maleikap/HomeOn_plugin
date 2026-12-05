"""Read-only HomeOn RS485 module sensors."""

from datetime import timedelta
import logging

from homeassistant.components.sensor import SensorEntity
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
    UpdateFailed,
)

from .const import CONF_HOST, CONF_PORT, DOMAIN
from .pjon_serial import CONF_SERIAL_PORT, ModuleState, read_serial_states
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

    async def _async_update_data(self) -> dict[int, ModuleState]:
        try:
            if self.serial_port:
                return await self.hass.async_add_executor_job(
                    read_serial_states, self.serial_port, self.modules
                )
            outputs = await async_read_outputs(self.host, self.port, self.modules)
            return {module: ModuleState(outputs=ports) for module, ports in outputs.items()}
        except (OSError, ValueError, TimeoutError) as err:
            raise UpdateFailed(f"HomeOn RS485 {self.endpoint}: {err}") from err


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
