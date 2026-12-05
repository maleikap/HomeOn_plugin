"""Switches for outputs reported by local USB–RS485 modules."""

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import HomeOnConfigEntry
from .const import DOMAIN


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HomeOnConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    added: set[tuple[int, int]] = set()

    @callback
    def add_reported_outputs() -> None:
        entities = []
        for module, state in (coordinator.data or {}).items():
            for channel in sorted(state.outputs):
                key = (module, channel)
                if key not in added:
                    added.add(key)
                    entities.append(HomeOnRS485Output(coordinator, module, channel))
        if entities:
            async_add_entities(entities)

    entry.async_on_unload(coordinator.async_add_listener(add_reported_outputs))
    add_reported_outputs()


class HomeOnRS485Output(CoordinatorEntity, SwitchEntity):
    """Control a single output using the module's reported state."""

    _attr_has_entity_name = True

    def __init__(self, coordinator, module: int, channel: int) -> None:
        super().__init__(coordinator)
        self._module = module
        self._channel = channel
        address = f"rs485:{coordinator.endpoint}:{module}"
        self._attr_unique_id = f"{address}:output:{channel}"
        self._attr_name = f"Wyjście {channel + 1}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, address)})

    @property
    def is_on(self) -> bool | None:
        state = (self.coordinator.data or {}).get(self._module)
        return state.outputs.get(self._channel) if state else None

    @property
    def available(self) -> bool:
        return super().available and self.is_on is not None

    async def async_turn_on(self, **kwargs) -> None:
        await self.coordinator.async_set_output(self._module, self._channel, True)

    async def async_turn_off(self, **kwargs) -> None:
        await self.coordinator.async_set_output(self._module, self._channel, False)
