"""Common entity identity and in-memory updates."""

from homeassistant.core import callback
from homeassistant.helpers.entity import DeviceInfo, Entity

from . import CibusConfigEntry
from .const import DOMAIN


class CibusEntity(Entity):
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, entry: CibusConfigEntry, recipient: str, kind: str) -> None:
        self.entry = entry
        self.recipient = recipient
        self._attr_unique_id = f"{entry.unique_id}_{recipient}_{kind}"
        self._attr_translation_key = f"{recipient}_{kind}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, str(entry.unique_id))},
            name="Cibus Pluxee",
            manufacturer="Pluxee",
            model="Cibus account",
        )

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()

        @callback
        def changed() -> None:
            self.async_write_ha_state()

        self.entry.runtime_data.listeners.add(changed)
        self.async_on_remove(lambda: self.entry.runtime_data.listeners.discard(changed))
