"""Contract tests use synthetic accounts and never call Cibus."""

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.cibus_pluxee.client import (
    APPLICATION_ID,
    CAPIR_URL,
    MOBILE_URL,
    CannotConnect,
    CibusClient,
    CibusError,
    InvalidAuth,
    InvalidResponse,
    PermissionDenied,
    RateLimited,
    session_token,
)

TOKEN = "synthetic-session-for-tests-only"


class Response:
    def __init__(self, body=None, status=200, error=None):
        self.body, self.status, self.error = body, status, error

    async def __aenter__(self):
        if self.error:
            raise self.error
        return self

    async def __aexit__(self, *args):
        pass

    async def json(self):
        return self.body


class Session:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self.responses.pop(0)


def code_body(**overrides):
    data = {
        "paycode": 123456789,
        "wepCycleId": 123,
        "expirationTime": (datetime.now(UTC) + timedelta(minutes=20)).isoformat(),
    }
    data.update(overrides)
    return {"status": 200, "data": data}


def friend_body(ids=(20,)):
    return {
        "code": 0,
        "wep_shared_users": [{"user_id": x, "f_name": "Synthetic", "l_name": str(x)} for x in ids],
        "shared_users": [{"user_id": 99}],
        "shared_by_users": [{"user_id": 98}],
    }


async def test_account_without_shared_friends_returns_empty_picker():
    assert await CibusClient(Session(Response({"code": 0, "wep_shared_users": None})), TOKEN).friends() == []


async def test_personal_code_contract_and_no_invented_location():
    session = Session(Response(code_body(paycode="00123456")))
    code = await CibusClient(session, TOKEN).generate_code()
    assert code.code == "00123456"
    assert code.valid
    assert "00123456" not in repr(code)
    assert session.calls[0][0] == f"{CAPIR_URL}/payments/genPaycode"
    request = session.calls[0][1]
    assert request["json"] == {"latitude": "", "longitude": ""}
    assert request["headers"]["Authorization"] == TOKEN
    assert request["headers"]["Application-Id"] == APPLICATION_ID
    assert request["allow_redirects"] is False


async def test_friend_code_requires_mobile_payment_sharing():
    session = Session(Response(friend_body()), Response(code_body()))
    await CibusClient(session, TOKEN).generate_code(20)
    assert session.calls[0][0] == MOBILE_URL
    assert session.calls[0][1]["json"] == {"type": "prx_share_status"}
    assert session.calls[1][1]["json"]["requestedForUserId"] == 20


@pytest.mark.parametrize("user_id", [98, 99, 42])
async def test_other_sharing_directions_do_not_authorize_friend_codes(user_id):
    session = Session(Response(friend_body()))
    with pytest.raises(PermissionDenied):
        await CibusClient(session, TOKEN).generate_code(user_id)
    assert len(session.calls) == 1


@pytest.mark.parametrize("status,error", [(401, InvalidAuth), (403, PermissionDenied), (429, RateLimited)])
async def test_http_errors_do_not_retry(status, error):
    session = Session(Response(status=status))
    with pytest.raises(error):
        await CibusClient(session, TOKEN).generate_code()
    assert len(session.calls) == 1


async def test_timeout_has_unknown_outcome_and_no_retry():
    session = Session(Response(error=TimeoutError(TOKEN)))
    with pytest.raises(CannotConnect) as error:
        await CibusClient(session, TOKEN).generate_code()
    assert len(session.calls) == 1
    assert TOKEN not in str(error.value)


@pytest.mark.parametrize(
    "data",
    [
        {"paycode": True},
        {"paycode": None},
        {"paycode": -1},
        {"expirationTime": "2026-01-01T00:00:00"},
        {"expirationTime": "2020-01-01T00:00:00Z"},
        {"expirationTime": "nonsense"},
    ],
)
async def test_malformed_or_expired_code_is_never_presented(data):
    with pytest.raises(InvalidResponse):
        await CibusClient(Session(Response(code_body(**data))), TOKEN).generate_code()


@pytest.mark.parametrize(
    "body",
    [
        {"status": True, "data": {}},
        {"data": {}},
        {"status": 400, "data": {}},
        {"status": 200, "data": {}, "error": {"message": TOKEN}},
    ],
)
async def test_explicit_success_required_and_raw_errors_not_exposed(body):
    with pytest.raises(CibusError) as error:
        await CibusClient(Session(Response(body)), TOKEN).generate_code()
    assert TOKEN not in str(error.value)


@pytest.mark.parametrize("value", ["", "a" * 15, "a" * 17000, " x" * 20, "x" * 20 + "\r\nX: 1", None])
def test_rejects_empty_or_unsafe_tokens(value):
    with pytest.raises(InvalidAuth):
        session_token(value)


async def test_account_and_legacy_auth_expiry():
    account = await CibusClient(
        Session(Response({"code": 0, "user_id": 10, "f_name": "Synthetic", "l_name": "User"})),
        TOKEN,
    ).account()
    assert account.user_id == 10
    with pytest.raises(InvalidAuth):
        await CibusClient(Session(Response({"code": 172})), TOKEN).account()
