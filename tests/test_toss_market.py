from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import pytest

from stock_lab_core.toss_market import MarketClient, TossError, is_owner


@pytest.mark.parametrize("mode,logged,verified,email,owner,expected", [
    ("google", True, True, "A@test", "a@test", True),
    ("google", True, True, "b@test", "a@test", False),
    ("google", True, False, "a@test", "a@test", False),
    ("google", False, True, "a@test", "a@test", False),
    ("password", True, True, "a@test", "a@test", False),
    ("public_demo", True, True, "a@test", "a@test", False),
    ("google", True, True, "", "", False),
])
def test_owner(mode, logged, verified, email, owner, expected):
    assert is_owner(mode, logged, verified, email, owner) == expected


def test_token_and_revoked_response(monkeypatch):
    monkeypatch.setattr("stock_lab_core.toss_market.time.sleep", lambda _: None)
    c = MarketClient("id", "fixture")
    response = Mock(status_code=200, headers={})
    response.json.return_value = {"access_token": "example", "expires_in": 86399, "token_type": "Bearer"}
    c._http.request = Mock(return_value=response)
    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(lambda _: c.connect(), range(2))) == [False, True]
    assert c._http.request.call_count == 1
    response.status_code = 401
    response.json.return_value = {"error": {"code": "token-revoked", "message": "secret text"}}
    with pytest.raises(TossError, match="token-revoked") as err:
        c.read("prices", symbols="005930")
    assert "secret text" not in str(err.value)
    with pytest.raises(TossError, match="owner-connect-required"):
        c.read("prices", symbols="005930")
    assert c._http.request.call_count == 2
    with pytest.raises(ValueError):
        c.read("sector", path_args={"sector": "../orders"})
    with pytest.raises(KeyError):
        c.read("orders")

@pytest.mark.parametrize("status,code", [(403, "ip-not-allowed"), (404, "stock-not-found"), (429, "too-many-requests")])
def test_read_failure_is_separate_from_auth(status, code):
    c = MarketClient("example", "fixture")
    c._token, c._expires = "test-token", float("inf")
    response = Mock(status_code=status, headers={"Retry-After": "20", "X-Request-Id": "safe-id"})
    response.json.return_value = {"error": {"code": code, "message": "private upstream body"}}
    c._http.request = Mock(return_value=response)
    with pytest.raises(TossError, match=code) as err:
        c.read("prices", symbols="SAMPLE")
    assert err.value.request_id == "safe-id" and "private upstream body" not in str(err.value)
    if status == 429:
        with pytest.raises(TossError, match="retry-after"):
            c.read("prices", symbols="SAMPLE")
    assert c._http.request.call_count == 1


def test_expiry_requires_explicit_connect_and_cloud_stays_paused(monkeypatch):
    from stock_lab_core import toss_panel
    c = MarketClient("example", "fixture")
    c._token, c._expires = "old", 0
    c._http.request = Mock()
    with pytest.raises(TossError, match="owner-connect-required"):
        c.read("prices", symbols="SAMPLE")
    c._http.request.assert_not_called()
    monkeypatch.delenv("STOCK_LAB_TOSS_PC_ENABLED", raising=False)
    assert toss_panel.connection("google", "owner@example.test") is None
