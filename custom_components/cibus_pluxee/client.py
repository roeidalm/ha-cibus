"""Small asynchronous client for the app's payment-code flow.

The client accepts an existing authenticated session. Password login and its
reCAPTCHA/2FA run on the official website via the separate login helper.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import aiohttp

CAPIR_URL = "https://api.capir.pluxee.co.il"
MOBILE_URL = "https://api.mobile.pluxee.co.il/mobile/main.py"
APPLICATION_ID = "AC85153B-92F4-4B23-8514-4F6020289560"
AUTH_CODES = {172, 173, 174, 175, 176, 177, 179}


class CibusError(Exception):
    """A sanitized Cibus error without a response body or credentials."""


class InvalidAuth(CibusError):
    """The session has expired or was rejected."""


class CannotConnect(CibusError):
    """The request failed; a mutating request must not be retried implicitly."""


class InvalidResponse(CibusError):
    """The API returned an unsupported response."""


class PermissionDenied(CibusError):
    """The selected recipient is not authorized for mobile payment codes."""


class RateLimited(CibusError):
    """Cibus rejected the request due to rate limiting."""


@dataclass(frozen=True)
class Recipient:
    user_id: int
    name: str


@dataclass(frozen=True)
class PaymentCode:
    code: str = field(repr=False)
    expires_at: datetime

    @property
    def valid(self) -> bool:
        return self.expires_at > datetime.now(UTC)

    def as_response(self) -> dict[str, str]:
        return {"code": self.code, "expires_at": self.expires_at.isoformat()}


def positive_id(value: Any) -> int:
    """Reject booleans, fractional values and invalid recipient identities."""
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise InvalidResponse("Missing or invalid account identity")
    if isinstance(value, str) and not value.isdecimal():
        raise InvalidResponse("Missing or invalid account identity")
    result = int(value)
    if result <= 0:
        raise InvalidResponse("Missing or invalid account identity")
    return result


def session_token(value: Any) -> str:
    """Accept a token, without accepting header injection or empty values."""
    if not isinstance(value, str) or not 16 <= len(value) <= 16384:
        raise InvalidAuth("Invalid session token")
    if value != value.strip() or any(ord(c) < 33 or ord(c) > 126 for c in value):
        raise InvalidAuth("Invalid session token")
    return value


class CibusClient:
    """Only account identity, payment-authorized friends and code generation."""

    def __init__(self, session: aiohttp.ClientSession, token: str) -> None:
        self._session = session
        self._token = session_token(token)

    async def _request(self, url: str, payload: dict, *, capir: bool = False) -> dict:
        headers = {
            "Authorization": self._token,
            "Application-Id": APPLICATION_ID,
            "Client-Source": "mobile_app",
            "X-Version": "5.13",
            "X-TIME": str(int(time.time())),
            "Accept-Language": "he",
        }
        try:
            async with self._session.post(
                url,
                json=payload,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=20),
                allow_redirects=False,
            ) as response:
                if response.status == 401:
                    raise InvalidAuth("Log in again to renew the Cibus session")
                if response.status == 403:
                    raise PermissionDenied("Cibus did not authorize this operation")
                if response.status == 429:
                    raise RateLimited("Too many requests; try again later")
                if response.status >= 500:
                    raise CannotConnect("Cibus is unavailable; the request was not retried")
                if response.status >= 300:
                    raise CibusError("Cibus rejected the request")
                try:
                    body = await response.json()
                except (ValueError, aiohttp.ContentTypeError):
                    raise InvalidResponse("Cibus returned an unsupported response") from None
        except (TimeoutError, aiohttp.ClientError):
            raise CannotConnect("Connection failed; the request was not retried") from None
        if not isinstance(body, dict):
            raise InvalidResponse("Cibus returned an unsupported response")
        if capir:
            status = body.get("status")
            if status == 401:
                raise InvalidAuth("Log in again to renew the Cibus session")
            if status == 403:
                raise PermissionDenied("Cibus did not authorize this operation")
            if status == 429:
                raise RateLimited("Too many requests; try again later")
            if isinstance(status, bool) or not isinstance(status, int) or not 200 <= status < 300:
                raise CibusError("Cibus did not confirm the operation")
            if body.get("error"):
                raise CibusError("Cibus did not confirm the operation")
            data = body.get("data")
            if not isinstance(data, dict):
                raise InvalidResponse("Cibus returned no data")
            return data
        code = body.get("code")
        if isinstance(code, int) and not isinstance(code, bool) and code in AUTH_CODES:
            raise InvalidAuth("Log in again to renew the Cibus session")
        if type(code) is not int or code != 0:
            raise CibusError("Cibus did not confirm the operation")
        return body

    async def account(self) -> Recipient:
        data = await self._request(MOBILE_URL, {"type": "prx_user_info"})
        name = " ".join(str(data.get(k) or "").strip() for k in ("f_name", "l_name")).strip()
        return Recipient(positive_id(data.get("user_id")), name or "Cibus")

    async def friends(self) -> list[Recipient]:
        data = await self._request(MOBILE_URL, {"type": "prx_share_status"})
        # This is the exact list used by the app's mobile-payment friend picker.
        # shared_users and shared_by_users are other sharing directions/contexts.
        rows = data.get("wep_shared_users")
        if rows is None:
            return []
        if not isinstance(rows, list):
            raise InvalidResponse("Cibus returned no payment-friend list")
        recipients = {}
        for row in rows:
            if not isinstance(row, dict):
                raise InvalidResponse("Cibus returned an invalid payment friend")
            user_id = positive_id(row.get("user_id"))
            name = " ".join(str(row.get(k) or "").strip() for k in ("f_name", "l_name")).strip()
            recipients[user_id] = Recipient(user_id, name or str(user_id))
        return list(recipients.values())

    async def generate_code(self, friend_id: int | None = None) -> PaymentCode:
        payload: dict[str, Any] = {"latitude": "", "longitude": ""}
        if friend_id is not None:
            friend_id = positive_id(friend_id)
            if friend_id not in {friend.user_id for friend in await self.friends()}:
                raise PermissionDenied("The selected friend is no longer authorized")
            payload["requestedForUserId"] = friend_id
        data = await self._request(f"{CAPIR_URL}/payments/genPaycode", payload, capir=True)
        code = data.get("paycode")
        if isinstance(code, bool) or not isinstance(code, (int, str)) or not str(code).isdecimal():
            raise InvalidResponse("Cibus returned no payment code")
        if not 1 <= len(str(code)) <= 32 or int(code) <= 0:
            raise InvalidResponse("Cibus returned an invalid payment code")
        try:
            expires = datetime.fromisoformat(data["expirationTime"].replace("Z", "+00:00"))
            if expires.tzinfo is None:
                raise ValueError
        except (KeyError, ValueError, TypeError, AttributeError):
            raise InvalidResponse("Cibus returned no valid expiry time") from None
        result = PaymentCode(str(code), expires.astimezone(UTC))
        if not result.valid:
            raise InvalidResponse("Cibus returned an expired code")
        return result
