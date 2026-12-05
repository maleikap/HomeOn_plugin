"""The HomeOn integration."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .api import HomeOnAPI
from .const import CONF_HOST, CONF_PORT
from .rs485 import CONF_RS485_MODULES
from .rs485_sensor import HomeOnRS485Coordinator

PLATFORMS: list[Platform] = [Platform.LIGHT, Platform.COVER, Platform.SENSOR]

def _rs485_platforms(coordinator: HomeOnRS485Coordinator) -> list[Platform]:
    return [Platform.SENSOR, Platform.SWITCH, Platform.COVER] if coordinator.serial_port else [Platform.SENSOR]


type HomeOnConfigEntry = ConfigEntry[HomeOnAPI | HomeOnRS485Coordinator]


async def async_setup_entry(hass: HomeAssistant, entry: HomeOnConfigEntry) -> bool:
    """Set up HomeOn from a config entry."""
    if CONF_RS485_MODULES in entry.data:
        coordinator = HomeOnRS485Coordinator(hass, entry)
        entry.runtime_data = coordinator
        try:
            await coordinator.async_refresh()
            await hass.config_entries.async_forward_entry_setups(entry, _rs485_platforms(coordinator))
        except BaseException:
            await coordinator.async_close()
            raise
        coordinator.start_listener(entry)
        return True

    api = HomeOnAPI(hass, entry.data[CONF_HOST], entry.data[CONF_PORT])
    entry.runtime_data = api

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    await api.async_start()
    return True


async def async_unload_entry(hass: HomeAssistant, entry: HomeOnConfigEntry) -> bool:
    """Unload a HomeOn config entry."""
    if isinstance(entry.runtime_data, HomeOnRS485Coordinator):
        coordinator = entry.runtime_data
        unloaded = await hass.config_entries.async_unload_platforms(entry, _rs485_platforms(coordinator))
        if unloaded:
            await coordinator.async_close()
        return unloaded

    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        await entry.runtime_data.async_stop()
    return unload_ok
