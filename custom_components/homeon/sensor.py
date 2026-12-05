"""Sensor platform for HomeOn."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import UnitOfTemperature
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import HomeOnConfigEntry
from .const import DOMAIN
from .entity import HomeOnEntity
from .rs485_sensor import INPUT_EVENT, HomeOnRS485Coordinator, HomeOnRS485Module


async def async_setup_entry(
    hass: Any,
    config_entry: HomeOnConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up HomeOn sensors."""
    api = config_entry.runtime_data
    if isinstance(api, HomeOnRS485Coordinator):
        async_add_entities(HomeOnRS485Module(api, module) for module in api.modules)
        if api.serial_port:
            _setup_rs485_inputs(config_entry, api, async_add_entities)
        return

    @callback
    def add_temperature(
        device: int, id: int, value: int | float, **kwargs: Any
    ) -> None:
        entity = HomeOnTemperature(api, device, id)
        if entity.unique_id in api.entities:
            return
        api.entities.add(entity.unique_id)
        api.register_cb(
            entity._is_temperature,
            match={"device": device, "method": "is_temperature", "id": id},
        )
        entity._is_temperature(value)
        async_add_entities([entity])

    @callback
    def add_counter(device: int, id: int, value: Any, **kwargs: Any) -> None:
        entity = HomeOnCounter(api, device, id)
        if entity.unique_id in api.entities:
            return
        api.entities.add(entity.unique_id)
        api.register_cb(
            entity._is_counter,
            match={"device": device, "method": "is_counter", "id": id},
        )
        entity._is_counter(value)
        async_add_entities([entity])

    api.register_cb(add_temperature, match={"method": "is_temperature"})
    api.register_cb(add_counter, match={"method": "is_counter"})


class HomeOnTemperature(HomeOnEntity, SensorEntity):
    """Representation of a HomeOn temperature sensor."""

    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 1

    def __init__(self, api: Any, device: int, sensor_id: int) -> None:
        super().__init__(api, device)
        self._sensor_id = sensor_id
        self._attr_unique_id = f"homeon_{api.host}_{device}_temperature_{sensor_id}"
        self._default_name = f"Temperature {sensor_id}"
        self._attr_native_value: float | None = None

    @property
    def name(self) -> str:
        return self._api.db.get_temperature_alias(
            self._sensor_id, self._default_name
        )

    @callback
    def _is_temperature(self, value: int | float, **kwargs: Any) -> None:
        try:
            self._attr_native_value = round(float(value), 1)
        except (TypeError, ValueError):
            self._attr_native_value = None
        self._write_state()


class HomeOnCounter(HomeOnEntity, SensorEntity):
    """Representation of a HomeOn counter."""

    _attr_state_class = SensorStateClass.TOTAL_INCREASING

    def __init__(self, api: Any, device: int, counter_id: int) -> None:
        super().__init__(api, device)
        self._counter_id = counter_id
        self._attr_unique_id = f"homeon_{api.host}_{device}_counter_{counter_id}"
        self._default_name = f"Counter {counter_id + 1}"
        self._attr_native_value: int | float | None = None

    @property
    def name(self) -> str:
        return self._api.db.get_counter_alias(
            self._device, self._counter_id, self._default_name
        )

    @callback
    def _is_counter(self, value: Any, **kwargs: Any) -> None:
        self._attr_native_value = value if isinstance(value, (int, float)) else None
        self._write_state()


def _setup_rs485_inputs(entry, coordinator, async_add_entities) -> None:
    added: set[tuple[int, int]] = set()

    @callback
    def add_inputs() -> None:
        entities = []
        for module in coordinator.data or {}:
            for channel in range(6):
                key = (module, channel)
                if key not in added:
                    added.add(key)
                    entities.append(HomeOnRS485Input(coordinator, module, channel))
        if entities:
            async_add_entities(entities)

    entry.async_on_unload(coordinator.async_add_listener(add_inputs))
    add_inputs()


class HomeOnRS485Input(CoordinatorEntity, SensorEntity):
    """Expose the last physical button event on this channel."""

    _attr_has_entity_name = True

    def __init__(self, coordinator, module: int, channel: int) -> None:
        super().__init__(coordinator)
        self._module = module
        self._channel = channel
        address = f"rs485:{coordinator.endpoint}:{module}"
        self._attr_unique_id = f"{address}:input:{channel}"
        self._attr_name = f"Wejście {channel + 1}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, address)})

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.hass.bus.async_listen(INPUT_EVENT, self._input_reported))

    @callback
    def _input_reported(self, event) -> None:
        data = event.data
        if (
            data["endpoint"] == self.coordinator.endpoint
            and data["module"] == self._module
            and data["channel"] == self._channel + 1
        ):
            self.async_write_ha_state()

    @property
    def native_value(self) -> int | None:
        return self.coordinator.input_values.get((self._module, self._channel))

    @property
    def available(self) -> bool:
        return super().available and self._module in (self.coordinator.data or {})
