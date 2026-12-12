"""Import a verified session and select a payment-authorized friend."""

from __future__ import annotations

import json
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.components.file_upload import process_uploaded_file
from homeassistant.config_entries import SOURCE_REAUTH
from homeassistant.const import CONF_TOKEN
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    FileSelector,
    FileSelectorConfig,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from . import CibusConfigEntry
from .client import CannotConnect, CibusClient, CibusError, InvalidAuth, session_token
from .const import CONF_FRIEND_ID, CONF_FRIEND_NAME, DOMAIN


def read_upload(hass, file_id: str) -> str:
    with process_uploaded_file(hass, file_id) as path:
        if path.stat().st_size > 32768:
            raise ValueError("Session file too large")
        return path.read_text(encoding="utf-8")


def parse_session(raw: str) -> str:
    if not isinstance(raw, str) or len(raw) > 32768:
        raise ValueError("Invalid session")
    data = json.loads(raw)
    if not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] != 1:
        raise ValueError("Unsupported session")
    return session_token(data.get("token"))


class CibusConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        return self.async_show_menu(step_id="user", menu_options=["import_file", "import_session"])

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> FlowResult:
        return await self.async_step_user()

    async def _finish(self, raw: str) -> FlowResult:
        token = parse_session(raw)
        client = CibusClient(async_get_clientsession(self.hass), token)
        account = await client.account()
        # Configuration performs read-only calls, never payment-code generation.
        await self.async_set_unique_id(str(account.user_id))
        data = {CONF_TOKEN: token}
        if self.source == SOURCE_REAUTH:
            self._abort_if_unique_id_mismatch(reason="wrong_account")
            return self.async_update_reload_and_abort(self._get_reauth_entry(), data_updates=data)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title="Cibus Pluxee", data=data)

    async def async_step_import_session(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        errors = {}
        if user_input is not None:
            try:
                return await self._finish(user_input["session_json"])
            except (ValueError, TypeError, KeyError):
                errors["base"] = "invalid_session"
            except InvalidAuth:
                errors["base"] = "invalid_auth"
            except CannotConnect:
                errors["base"] = "cannot_connect"
            except CibusError:
                errors["base"] = "request_failed"
        return self.async_show_form(
            step_id="import_session",
            data_schema=vol.Schema(
                {
                    vol.Required("session_json"): TextSelector(
                        TextSelectorConfig(type=TextSelectorType.PASSWORD)
                    ),
                }
            ),
            errors=errors,
        )

    async def async_step_import_file(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        errors = {}
        if user_input is not None:
            try:
                raw = await self.hass.async_add_executor_job(
                    read_upload, self.hass, user_input["session_file"]
                )
                result = await self.async_step_import_session({"session_json": raw})
                if result["type"] != "form":
                    return result
                errors = result.get("errors", {})
            except (OSError, ValueError, TypeError, KeyError):
                errors["base"] = "invalid_session"
        return self.async_show_form(
            step_id="import_file",
            data_schema=vol.Schema(
                {
                    vol.Required("session_file"): FileSelector(FileSelectorConfig(accept=".json")),
                }
            ),
            errors=errors,
        )

    @staticmethod
    def async_get_options_flow(config_entry: CibusConfigEntry) -> CibusOptionsFlow:
        return CibusOptionsFlow()


class CibusOptionsFlow(config_entries.OptionsFlow):
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        errors = {}
        friends = []
        try:
            client = CibusClient(async_get_clientsession(self.hass), self.config_entry.data[CONF_TOKEN])
            friends = await client.friends()
        except InvalidAuth:
            return self.async_abort(reason="invalid_auth")
        except CibusError:
            errors["base"] = "cannot_connect"
        allowed = {str(friend.user_id): friend for friend in friends}
        if user_input is not None:
            selected = user_input.get(CONF_FRIEND_ID, "none")
            if selected == "none":
                return self.async_create_entry(title="", data={})
            if selected in allowed and not errors:
                friend = allowed[selected]
                return self.async_create_entry(
                    title="",
                    data={CONF_FRIEND_ID: friend.user_id, CONF_FRIEND_NAME: friend.name},
                )
            if not errors:
                errors["base"] = "friend_not_authorized"
        options = [SelectOptionDict(value="none", label="—")]
        options.extend(SelectOptionDict(value=str(friend.user_id), label=friend.name) for friend in friends)
        current = str(self.config_entry.options.get(CONF_FRIEND_ID, "none"))
        if current not in allowed:
            current = "none"
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_FRIEND_ID, default=current): SelectSelector(
                        SelectSelectorConfig(options=options)
                    ),
                }
            ),
            errors=errors,
        )
