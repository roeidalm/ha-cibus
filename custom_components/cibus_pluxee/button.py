"""Explicit actions to obtain personal or linked-friend codes."""

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import CibusConfigEntry, async_generate, async_refresh_friends
from .entity import CibusEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CibusConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    async_add_entities(
        [
            CibusCodeButton(entry, "self"),
            CibusCodeButton(entry, "friend"),
            CibusRefreshFriendsButton(entry),
        ]
    )


class CibusCodeButton(CibusEntity, ButtonEntity):
    _attr_icon = "mdi:qrcode"

    def __init__(self, entry: CibusConfigEntry, recipient: str) -> None:
        super().__init__(entry, recipient, "generate")

    @property
    def available(self) -> bool:
        return self.recipient == "self" or self.entry.runtime_data.friend_id is not None

    async def async_press(self) -> None:
        await async_generate(self.hass, self.entry, self.recipient)


class CibusRefreshFriendsButton(CibusEntity, ButtonEntity):
    _attr_icon = "mdi:account-sync"

    def __init__(self, entry: CibusConfigEntry) -> None:
        super().__init__(entry, "friends", "refresh")

    async def async_press(self) -> None:
        await async_refresh_friends(self.hass, self.entry)
