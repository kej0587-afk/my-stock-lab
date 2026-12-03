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
