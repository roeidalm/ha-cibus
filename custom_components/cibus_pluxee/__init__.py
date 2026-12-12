"""Home Assistant integration for personal Cibus payment codes."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import cast

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import CONF_TOKEN, Platform
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady, HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.typing import ConfigType

from .client import CibusClient, CibusError, InvalidAuth
from .const import CONF_FRIEND_ID, DOMAIN, SERVICE_DISMISS_CODE, SERVICE_GENERATE_CODE
from .runtime import CibusRuntime

PLATFORMS = [Platform.BUTTON, Platform.SENSOR, Platform.SELECT]
type CibusConfigEntry = ConfigEntry[CibusRuntime]
CODE_SERVICE_FIELDS = {
    vol.Required("config_entry_id"): str,
    vol.Optional("recipient", default="self"): vol.In(["self", "friend"]),
}


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    def get_entry(call: ServiceCall) -> CibusConfigEntry:
        entry = hass.config_entries.async_get_entry(call.data["config_entry_id"])
        if entry is None or entry.domain != DOMAIN or entry.state is not ConfigEntryState.LOADED:
            raise HomeAssistantError("Select a loaded Cibus integration")
        return cast(CibusConfigEntry, entry)

    async def generate(call: ServiceCall) -> ServiceResponse:
        code = await async_generate(
            hass, get_entry(call), call.data["recipient"], force_new=call.data["force_new"]
        )
        return code.as_response()

    async def dismiss(call: ServiceCall) -> None:
        await get_entry(call).runtime_data.dismiss(call.data["recipient"])

    hass.services.async_register(
        DOMAIN,
        SERVICE_GENERATE_CODE,
        generate,
        schema=vol.Schema({**CODE_SERVICE_FIELDS, vol.Optional("force_new", default=False): bool}),
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_DISMISS_CODE, dismiss, schema=vol.Schema(CODE_SERVICE_FIELDS)
    )
    return True


async def async_generate(
    hass: HomeAssistant, entry: CibusConfigEntry, recipient: str, *, force_new: bool = False
):
    try:
        return await entry.runtime_data.generate(recipient, force_new=force_new)
    except InvalidAuth:
        entry.runtime_data.clear("self")
        entry.runtime_data.clear("friend")
        entry.async_start_reauth(hass)
        raise HomeAssistantError("Cibus session expired; log in again") from None
    except CibusError as error:
        raise HomeAssistantError(str(error)) from None


async def async_setup_entry(hass: HomeAssistant, entry: CibusConfigEntry) -> bool:
    try:
        client = CibusClient(async_get_clientsession(hass), entry.data[CONF_TOKEN])
        await client.account()
        runtime = CibusRuntime(hass, client, entry.options.get(CONF_FRIEND_ID))
        await runtime.refresh_friends()
    except InvalidAuth as error:
        raise ConfigEntryAuthFailed("Cibus session expired") from error
    except CibusError as error:
        raise ConfigEntryNotReady(str(error)) from error
    entry.runtime_data = runtime
    entry.async_on_unload(entry.add_update_listener(async_options_updated))

    async def refresh(_now: datetime) -> None:
        try:
            await async_refresh_friends(hass, entry)
        except HomeAssistantError:
            pass

    entry.async_on_unload(async_track_time_interval(hass, refresh, timedelta(minutes=5)))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_options_updated(hass: HomeAssistant, entry: CibusConfigEntry) -> None:
    try:
        await entry.runtime_data.select_friend(entry.options.get(CONF_FRIEND_ID))
    except CibusError:
        await entry.runtime_data.select_friend(None)


async def async_refresh_friends(hass: HomeAssistant, entry: CibusConfigEntry) -> None:
    try:
        await entry.runtime_data.refresh_friends()
    except InvalidAuth:
        entry.runtime_data.clear("self")
        entry.runtime_data.clear("friend")
        entry.async_start_reauth(hass)
        raise HomeAssistantError("Cibus session expired; log in again") from None
    except CibusError as error:
        raise HomeAssistantError(str(error)) from None


async def async_unload_entry(hass: HomeAssistant, entry: CibusConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        entry.runtime_data.close()
    return unloaded
