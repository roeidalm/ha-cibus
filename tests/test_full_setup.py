"""Exercise real Home Assistant setup, platforms, selectors and actions offline."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import MappingProxyType, SimpleNamespace
from unittest.mock import AsyncMock, patch

from homeassistant import loader
from homeassistant.bootstrap import async_from_config_dict
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant

from custom_components.cibus_pluxee.client import PaymentCode, Recipient

COMPONENTS = Path(__file__).resolve().parents[1] / "custom_components"


async def test_full_component_setup_selection_action_refresh_and_unload(tmp_path):
    (tmp_path / "custom_components").symlink_to(COMPONENTS, target_is_directory=True)
    hass = HomeAssistant(str(tmp_path))
    loader.async_setup(hass)
    client = SimpleNamespace(
        account=AsyncMock(return_value=Recipient(10, "Synthetic account")),
        friends=AsyncMock(return_value=[Recipient(20, "Synthetic friend")]),
        generate_code=AsyncMock(return_value=PaymentCode("12345", datetime.now(UTC) + timedelta(minutes=20))),
    )
    try:
        await async_from_config_dict(
            {"homeassistant": {"latitude": 32, "longitude": 35, "time_zone": "Asia/Jerusalem"}},
            hass,
        )
        entry = ConfigEntry(
            version=1,
            minor_version=1,
            domain="cibus_pluxee",
            title="Cibus Test",
            data={"token": "synthetic-session-for-tests-only"},
            options={},
            source="user",
            unique_id="10",
            discovery_keys=MappingProxyType({}),
            subentries_data=[],
        )
        with patch("custom_components.cibus_pluxee.CibusClient", return_value=client):
            await hass.config_entries.async_add(entry)
            await hass.async_block_till_done()
        assert entry.state is ConfigEntryState.LOADED
        client.generate_code.assert_not_awaited()
        select_id = "select.cibus_pluxee_payment_code_friend"
        assert hass.states.get(select_id).attributes["options"] == ["—", "Synthetic friend"]
        await hass.services.async_call(
            "select",
            "select_option",
            {"entity_id": select_id, "option": "Synthetic friend"},
            blocking=True,
        )
        await hass.async_block_till_done()
        assert entry.options["friend_id"] == 20
        assert entry.runtime_data.friend_id == 20
        assert hass.states.get("button.cibus_pluxee_generate_friend_code").state != "unavailable"

        response = await hass.services.async_call(
            "cibus_pluxee",
            "generate_code",
            {"config_entry_id": entry.entry_id, "recipient": "friend"},
            blocking=True,
            return_response=True,
        )
        assert response["code"] == "12345"
        client.generate_code.assert_awaited_once_with(20)
        state = hass.states.get("sensor.cibus_pluxee_friend_payment_code")
        assert state.state == "valid"
        assert state.attributes["code"] == "12345"
        assert state.attributes["recipient_name"] == "Synthetic friend"

        # Requesting a fresh code must bypass the visible cache. Dismiss only
        # clears the local copy and must not create another code.
        entry.runtime_data._next_request = datetime.min.replace(tzinfo=UTC)
        client.generate_code.return_value = PaymentCode("54321", datetime.now(UTC) + timedelta(minutes=20))
        response = await hass.services.async_call(
            "cibus_pluxee",
            "generate_code",
            {"config_entry_id": entry.entry_id, "recipient": "friend", "force_new": True},
            blocking=True,
            return_response=True,
        )
        assert response["code"] == "54321"
        assert client.generate_code.await_count == 2
        await hass.services.async_call(
            "cibus_pluxee",
            "dismiss_code",
            {"config_entry_id": entry.entry_id, "recipient": "friend"},
            blocking=True,
        )
        assert client.generate_code.await_count == 2
        assert hass.states.get("sensor.cibus_pluxee_friend_payment_code").attributes["code"] is None

        client.friends.return_value.append(Recipient(21, "New friend"))
        await hass.services.async_call(
            "button",
            "press",
            {"entity_id": "button.cibus_pluxee_refresh_friends"},
            blocking=True,
        )
        assert "New friend" in hass.states.get(select_id).attributes["options"]
        await hass.services.async_call(
            "select",
            "select_option",
            {"entity_id": select_id, "option": "New friend"},
            blocking=True,
        )
        assert hass.states.get("sensor.cibus_pluxee_friend_payment_code").attributes["code"] is None
        assert entry.options["friend_id"] == 21
        runtime = entry.runtime_data
        assert await hass.config_entries.async_unload(entry.entry_id)
        assert not runtime.codes
        assert not runtime.listeners
    finally:
        await hass.async_stop()
