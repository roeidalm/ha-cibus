"""Check configuration, expiry, permissions and reauthentication behavior."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.exceptions import HomeAssistantError

from custom_components.cibus_pluxee import async_generate
from custom_components.cibus_pluxee.client import InvalidAuth, PaymentCode, PermissionDenied, Recipient
from custom_components.cibus_pluxee.config_flow import CibusConfigFlow, parse_session
from custom_components.cibus_pluxee.runtime import CibusRuntime
from custom_components.cibus_pluxee.sensor import CibusCodeSensor

TOKEN = "synthetic-session-for-tests-only"


def make_runtime(monkeypatch, friend_id=20):
    timers = []

    def schedule(hass, fn, expires):
        cancel = MagicMock()
        timers.append((fn, cancel, expires))
        return cancel

    monkeypatch.setattr("custom_components.cibus_pluxee.runtime.async_track_point_in_utc_time", schedule)
    client = SimpleNamespace(
        friends=AsyncMock(return_value=[Recipient(20, "Synthetic friend")]),
        generate_code=AsyncMock(
            return_value=PaymentCode("123456", datetime.now(UTC) + timedelta(minutes=20))
        ),
    )
    runtime = CibusRuntime(MagicMock(), client, friend_id)
    return runtime, timers


async def test_concurrent_presses_reuse_valid_code(monkeypatch):
    runtime, timers = make_runtime(monkeypatch)
    a, b = await asyncio.gather(runtime.generate("self"), runtime.generate("self"))
    assert a == b
    runtime.client.generate_code.assert_awaited_once()
    assert len(timers) == 1


async def test_timer_erases_code_and_unload_cancels_timer(monkeypatch):
    runtime, timers = make_runtime(monkeypatch)
    await runtime.generate("self")
    timers[0][0](datetime.now(UTC))
    assert not runtime.codes
    runtime._next_request = datetime.min.replace(tzinfo=UTC)
    await runtime.generate("self")
    runtime.close()
    assert not runtime.codes
    timers[1][1].assert_called_once()


@pytest.mark.parametrize("server_minutes", [2, 20])
async def test_display_deadline_hides_digits_even_if_timer_is_delayed(monkeypatch, server_minutes):
    class Clock(datetime):
        current = datetime(2026, 12, 12, 15, tzinfo=UTC)

        @classmethod
        def now(cls, tz=None):
            return cls.current.astimezone(tz)

    monkeypatch.setattr("custom_components.cibus_pluxee.runtime.datetime", Clock)
    runtime, timers = make_runtime(monkeypatch)
    server_expiry = Clock.current + timedelta(minutes=server_minutes)
    runtime.client.generate_code.return_value = PaymentCode("01234", server_expiry)
    sensor = CibusCodeSensor(SimpleNamespace(unique_id="10", runtime_data=runtime), "self")
    code = await runtime.generate("self")
    deadline = Clock.current + timedelta(minutes=min(5, server_minutes))
    assert code.expires_at == server_expiry
    assert timers[0][2] == deadline
    assert sensor.native_value == "valid"
    assert sensor.extra_state_attributes["code"] == "01234"
    assert sensor.extra_state_attributes["visible_until"] == deadline.isoformat()
    Clock.current = deadline
    assert sensor.native_value == "expired"
    assert sensor.extra_state_attributes["code"] is None
    timers[0][0](Clock.current)
    assert not runtime.codes


async def test_removed_friend_erases_existing_code_without_generation(monkeypatch):
    runtime, _ = make_runtime(monkeypatch)
    await runtime.generate("friend")
    runtime.client.friends.return_value = []
    with pytest.raises(PermissionDenied):
        await runtime.generate("friend")
    assert "friend" not in runtime.codes
    runtime.client.generate_code.assert_awaited_once()


async def test_new_friends_appear_after_refresh_without_reload(monkeypatch):
    runtime, _ = make_runtime(monkeypatch)
    await runtime.refresh_friends()
    assert runtime.friend_options == {"Synthetic friend": 20}
    runtime.client.friends.return_value.append(Recipient(21, "New friend"))
    await runtime.refresh_friends()
    assert runtime.friend_options == {"Synthetic friend": 20, "New friend": 21}
    await runtime.select_friend(21)
    assert runtime.friend_id == 21


async def test_changing_selected_friend_clears_previous_friend_code(monkeypatch):
    runtime, _ = make_runtime(monkeypatch)
    runtime.client.friends.return_value.append(Recipient(21, "New friend"))
    await runtime.refresh_friends()
    await runtime.generate("friend")
    await runtime.select_friend(21)
    assert runtime.friend_id == 21
    assert "friend" not in runtime.codes


async def test_removing_selected_friend_disables_selection(monkeypatch):
    runtime, _ = make_runtime(monkeypatch)
    await runtime.refresh_friends()
    runtime.client.friends.return_value = []
    await runtime.refresh_friends()
    assert runtime.friend_id is None
    assert runtime.friend_options == {}


async def test_selection_cannot_race_an_inflight_code(monkeypatch):
    runtime, _ = make_runtime(monkeypatch)
    runtime.client.friends.return_value.append(Recipient(21, "New friend"))
    await runtime.refresh_friends()
    started = asyncio.Event()
    finish = asyncio.Event()

    async def generate(_friend_id):
        started.set()
        await finish.wait()
        return PaymentCode("123456", datetime.now(UTC) + timedelta(minutes=20))

    runtime.client.generate_code.side_effect = generate
    generating = asyncio.create_task(runtime.generate("friend"))
    await started.wait()
    selecting = asyncio.create_task(runtime.select_friend(21))
    await asyncio.sleep(0)
    assert runtime.friend_id == 20
    finish.set()
    await asyncio.gather(generating, selecting)
    assert runtime.friend_id == 21
    assert "friend" not in runtime.codes


async def test_no_friend_selected_does_not_generate(monkeypatch):
    runtime, _ = make_runtime(monkeypatch, None)
    with pytest.raises(PermissionDenied):
        await runtime.generate("friend")
    runtime.client.generate_code.assert_not_awaited()


async def test_expired_session_starts_reauth_and_clears_codes(monkeypatch):
    runtime, _ = make_runtime(monkeypatch)
    runtime.client.generate_code.side_effect = InvalidAuth()
    entry = SimpleNamespace(runtime_data=runtime, async_start_reauth=MagicMock())
    with pytest.raises(HomeAssistantError):
        await async_generate(runtime.hass, entry, "self")
    entry.async_start_reauth.assert_called_once()
    assert not runtime.codes


async def test_sensor_keeps_code_out_of_state_and_recorder_attributes(monkeypatch):
    runtime, _ = make_runtime(monkeypatch)
    entry = SimpleNamespace(unique_id="10", runtime_data=runtime)
    sensor = CibusCodeSensor(entry, "self")
    assert sensor.native_value == "not_generated"
    await runtime.generate("self")
    assert sensor.native_value == "valid"
    assert sensor.extra_state_attributes["code"] == "123456"
    assert "code" in sensor._unrecorded_attributes
    assert sensor.device_class == SensorDeviceClass.ENUM
    runtime.clear("self")
    assert sensor.native_value == "expired"
    assert sensor.extra_state_attributes["code"] is None


@pytest.mark.parametrize("raw", ["{", "[]", '{"version":true}', '{"version":2}', "x" * 33000])
def test_invalid_import_is_rejected(raw):
    with pytest.raises((ValueError, InvalidAuth)):
        parse_session(raw)


async def test_import_verifies_account_without_generating_codes(monkeypatch):
    flow = CibusConfigFlow()
    flow.flow_id = "test"
    flow.hass = MagicMock()
    flow.async_set_unique_id = AsyncMock()
    flow._abort_if_unique_id_configured = MagicMock()
    client = SimpleNamespace(account=AsyncMock(return_value=Recipient(10, "Synthetic")))
    monkeypatch.setattr("custom_components.cibus_pluxee.config_flow.CibusClient", lambda *args: client)
    monkeypatch.setattr(
        "custom_components.cibus_pluxee.config_flow.async_get_clientsession", lambda *args: None
    )
    result = await flow.async_step_import_session(
        {"session_json": json.dumps({"version": 1, "token": TOKEN})}
    )
    assert result["type"] == "create_entry"
    assert result["data"] == {"token": TOKEN}
    flow.async_set_unique_id.assert_awaited_once_with("10")
    client.account.assert_awaited_once()
