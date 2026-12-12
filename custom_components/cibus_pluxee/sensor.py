"""Code validity state; the code attribute is excluded from Recorder history."""

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import CibusConfigEntry
from .entity import CibusEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CibusConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    async_add_entities([CibusCodeSensor(entry, recipient) for recipient in ("self", "friend")])


class CibusCodeSensor(CibusEntity, SensorEntity):
    _attr_icon = "mdi:ticket-confirmation-outline"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["not_generated", "valid", "expired"]
    _unrecorded_attributes = frozenset({"code"})

    def __init__(self, entry: CibusConfigEntry, recipient: str) -> None:
        super().__init__(entry, recipient, "code")
        self._generated = False

    @property
    def native_value(self) -> str:
        if self.entry.runtime_data.visible_code(self.recipient):
            self._generated = True
            return "valid"
        return "expired" if self._generated else "not_generated"

    @property
    def extra_state_attributes(self) -> dict:
        runtime = self.entry.runtime_data
        friend = runtime.friends.get(runtime.friend_id)
        attrs = {"recipient_name": friend.name if friend and self.recipient == "friend" else None}
        if (visible := runtime.visible_code(self.recipient)) is None:
            return {**attrs, "code": None, "expires_at": None, "visible_until": None}
        code, deadline = visible
        return {**attrs, **code.as_response(), "visible_until": deadline.isoformat()}
