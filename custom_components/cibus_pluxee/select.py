"""A live dropdown of friends authorized for mobile payment codes."""

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import CibusConfigEntry, async_refresh_friends
from .client import CibusError
from .const import CONF_FRIEND_ID, CONF_FRIEND_NAME
from .entity import CibusEntity

NO_FRIEND = "—"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CibusConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    async_add_entities([CibusFriendSelect(entry)])


class CibusFriendSelect(CibusEntity, SelectEntity):
    _attr_icon = "mdi:account-multiple"

    def __init__(self, entry: CibusConfigEntry) -> None:
        super().__init__(entry, "friend", "select")

    @property
    def available(self) -> bool:
        return self.entry.runtime_data.friends_available

    @property
    def options(self) -> list[str]:
        return [NO_FRIEND, *self.entry.runtime_data.friend_options]

    @property
    def current_option(self) -> str:
        runtime = self.entry.runtime_data
        return next(
            (name for name, user_id in runtime.friend_options.items() if user_id == runtime.friend_id),
            NO_FRIEND,
        )

    async def async_select_option(self, option: str) -> None:
        await async_refresh_friends(self.hass, self.entry)
        runtime = self.entry.runtime_data
        if option != NO_FRIEND and option not in runtime.friend_options:
            raise HomeAssistantError("This friend is no longer authorized for mobile payment")
        selected = runtime.friend_options.get(option)
        try:
            await runtime.select_friend(selected)
        except CibusError as error:
            raise HomeAssistantError(str(error)) from None
        options = dict(self.entry.options)
        options.pop(CONF_FRIEND_ID, None)
        options.pop(CONF_FRIEND_NAME, None)
        if selected is not None:
            options.update({CONF_FRIEND_ID: selected, CONF_FRIEND_NAME: option})
        self.hass.config_entries.async_update_entry(self.entry, options=options)
