"""Demand-driven code state, without background generation or persistent codes."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_track_point_in_utc_time

from .client import CibusClient, CibusError, PaymentCode, PermissionDenied, RateLimited, Recipient

DISPLAY_DURATION = timedelta(minutes=5)


class CibusRuntime:
    """Keep codes in memory for the shorter of five minutes and the server's expiry."""

    def __init__(self, hass: HomeAssistant, client: CibusClient, friend_id: int | None) -> None:
        self.hass = hass
        self.client = client
        self.friend_id = friend_id
        self.friends: dict[int, Recipient] = {}
        self.friends_available = False
        self.codes: dict[str, PaymentCode] = {}
        self._display_deadlines: dict[str, datetime] = {}
        self.listeners: set[Callable[[], None]] = set()
        self._timers: dict[str, Callable[[], None]] = {}
        self._lock = asyncio.Lock()
        self._next_request = datetime.min.replace(tzinfo=UTC)

    @property
    def friend_options(self) -> dict[str, int]:
        names = [friend.name for friend in self.friends.values()]
        return {
            (
                friend.name if names.count(friend.name) == 1 else f"{friend.name} ({friend.user_id})"
            ): friend.user_id
            for friend in self.friends.values()
        }

    async def refresh_friends(self) -> None:
        try:
            friends = await self.client.friends()
        except CibusError:
            self.friends_available = False
            self.notify()
            raise
        async with self._lock:
            self.friends = {friend.user_id: friend for friend in friends}
            self.friends_available = True
            if self.friend_id is not None and self.friend_id not in self.friends:
                self.friend_id = None
                self.clear("friend")
            self.notify()

    async def select_friend(self, friend_id: int | None) -> None:
        # Serialize selection with generation so an in-flight response cannot
        # appear under a different recipient after the dropdown changes.
        async with self._lock:
            if friend_id is not None and friend_id not in self.friends:
                raise PermissionDenied("This friend is not authorized for mobile payment")
            if self.friend_id != friend_id:
                self.friend_id = friend_id
                self.clear("friend")
                self.notify()

    @callback
    def notify(self) -> None:
        for listener in tuple(self.listeners):
            listener()

    @callback
    def clear(self, recipient: str) -> None:
        if cancel := self._timers.pop(recipient, None):
            cancel()
        self.codes.pop(recipient, None)
        self._display_deadlines.pop(recipient, None)
        self.notify()

    def visible_code(self, recipient: str) -> tuple[PaymentCode, datetime] | None:
        """Return a code only while it is eligible for display."""
        if (deadline := self._display_deadlines.get(recipient)) and datetime.now(UTC) < deadline:
            return self.codes[recipient], deadline
        return None

    async def dismiss(self, recipient: str) -> None:
        """Remove a displayed code locally without taking a payment action."""
        async with self._lock:
            self.clear(recipient)

    async def generate(self, recipient: str, *, force_new: bool = False) -> PaymentCode:
        if recipient not in {"self", "friend"}:
            raise PermissionDenied("Unknown recipient")
        async with self._lock:
            friend_id = self.friend_id if recipient == "friend" else None
            if recipient == "friend" and friend_id is None:
                raise PermissionDenied("Select a payment-authorized friend")
            if not force_new and self.visible_code(recipient):
                # New code requests validate sharing in the API client; reused
                # codes need the same current permission check.
                if friend_id is not None and friend_id not in {
                    x.user_id for x in await self.client.friends()
                }:
                    self.clear(recipient)
                    raise PermissionDenied("The selected friend is no longer authorized")
                if visible := self.visible_code(recipient):
                    return visible[0]
            if datetime.now(UTC) < self._next_request:
                raise RateLimited("Please wait five seconds before requesting another code")
            self._next_request = datetime.now(UTC) + timedelta(seconds=5)
            try:
                code = await self.client.generate_code(friend_id)
            except CibusError:
                self.notify()
                raise
            if cancel := self._timers.pop(recipient, None):
                cancel()
            self.codes[recipient] = code
            deadline = min(code.expires_at, datetime.now(UTC) + DISPLAY_DURATION)
            self._display_deadlines[recipient] = deadline

            @callback
            def expire(_now: datetime) -> None:
                if self._display_deadlines.get(recipient) == deadline:
                    self.clear(recipient)

            self._timers[recipient] = async_track_point_in_utc_time(self.hass, expire, deadline)
            self.notify()
            return code

    @callback
    def close(self) -> None:
        for cancel in self._timers.values():
            cancel()
        self._timers.clear()
        self.codes.clear()
        self._display_deadlines.clear()
        self.listeners.clear()
