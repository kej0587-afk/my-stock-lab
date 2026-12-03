"""Personal, read-only Toss Securities market data. No disk cache or account routes."""
from datetime import datetime
import re
import threading
import time
from zoneinfo import ZoneInfo

import requests

BASE = "https://openapi.tossinvest.com"
KST = ZoneInfo("Asia/Seoul")
# Constrain paths independently of widgets and caller-supplied symbols.
ROUTES = {
    "prices": "/api/v1/prices",
    "candles": "/api/v1/candles",
    "trades": "/api/v1/trades",
    "calendar": "/api/v1/market-calendar/{country}",
    "rank": "/api/v1/sectors/rankings",
    "sector": "/api/v1/sectors/{sector}",
    "members": "/api/v1/sectors/{sector}/stocks",
    "etfs": "/api/v1/sectors/{sector}/etfs",
    "index_flow": "/api/v1/market-indicators/{index}/investor-trading",
    "stock_flow": "/api/v1/stocks/{symbol}/investor-trading",
    "program": "/api/v1/stocks/{symbol}/program-trades",
}
PARAMETERS = {"country": r"KR|US", "sector": r"[0-9]{1,10}", "index": r"KOSPI|KOSDAQ", "symbol": r"[0-9]{6}"}


def is_owner(mode, logged_in, verified, email, owner):
    owner = str(owner or "").strip().casefold()
    return (mode == "google" and logged_in is True and verified is True and "@" in owner
            and str(email or "").strip().casefold() == owner)


def now():
    return datetime.now(KST).isoformat(timespec="seconds")


def _identifier(value):
    return value if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.:+/=-]{1,160}", value) else None


class TossError(Exception):
    def __init__(self, kind, status, code, request_id=None):
        self.kind, self.status, self.code = kind, status, code
        self.request_id, self.at = request_id, now()
        super().__init__(f"{kind} · HTTP {status or '미수신'} · {code or '원인 미확인'} · {self.at}"
                         + (f" · 요청 ID {request_id}" if request_id else ""))


class MarketClient:
    def __init__(self, client_id, secret):
        self._id, self._secret = client_id, secret
        self._token = None
        self._expires = self._next_request = self._retry_at = 0.0
        self._lock = threading.RLock()
        self._http = requests.Session()
        self._ws_lock = threading.Lock()

    def _request(self, method, kind, path, **kwargs):
        wait = self._retry_at - time.monotonic()
        if wait > 0:
            raise TossError(kind, 429, "retry-after")
        time.sleep(max(0, self._next_request - time.monotonic()))
        self._next_request = time.monotonic() + 1.05
        try:
            response = self._http.request(method, BASE + path, timeout=(4, 10), allow_redirects=False, **kwargs)
        except requests.RequestException:
            raise TossError(kind, None, "network-error") from None
        try:
            data = response.json()
        except ValueError:
            data = {}
        error = data.get("error") if isinstance(data, dict) else None
        meta = error if isinstance(error, dict) else {}
        request_id = _identifier(response.headers.get("X-Request-Id") or meta.get("requestId"))
        if response.status_code == 429:
            delay = response.headers.get("Retry-After", "")
            self._retry_at = time.monotonic() + (int(delay) if delay.isdigit() else 5)
        if response.status_code != 200:
            if response.status_code == 401:
                self._token = None
            raise TossError(kind, response.status_code, _identifier(meta.get("code") or error), request_id)
        if not isinstance(data, dict):
            raise TossError(kind, 200, "unexpected-response", request_id)
        return data, {"kind": kind, "status": 200, "at": now(), "request_id": request_id}

    def connect(self):
        """Called only for an explicit owner action. Rerenders cannot issue credentials."""
        with self._lock:
            if self._token and time.monotonic() < self._expires:
                return False
            data, audit = self._request("POST", "oauth2/token", "/oauth2/token", data={
                "grant_type": "client_credentials", "client_id": self._id, "client_secret": self._secret})
            lifetime = data.get("expires_in")
            if (not isinstance(data.get("access_token"), str) or not data["access_token"]
                    or data.get("token_type", "").lower() != "bearer"
                    or not isinstance(lifetime, int) or lifetime <= 0):
                raise TossError("oauth2/token", 200, "unexpected-response", audit["request_id"])
            self._token = data["access_token"]
            self._expires = time.monotonic() + lifetime - min(15, lifetime / 10)
            return True

    def _bearer(self):
        if not self._token or time.monotonic() >= self._expires:
            raise TossError("oauth2/token", None, "owner-connect-required")
        return {"Authorization": "Bearer " + self._token}

    def sample_trade(self, symbol):
        """Short, owner-triggered subscription. No background collection or token renewal."""
        import json
        from websockets.sync.client import connect
        if not re.fullmatch(r"(?:[0-9]{6}|[A-Z][A-Z0-9.-]{0,9})", symbol):
            raise ValueError("종목 코드 미확인")
        if not self._ws_lock.acquire(blocking=False):
            raise TossError("trade-ws", None, "subscription-busy")
        try:
            with self._lock:
                headers = self._bearer()
            channel = "trade:kr" if symbol.isdigit() else "trade:us"
            topic = f"{channel}:{symbol}"
            with connect("wss://openapi-ws.tossinvest.com/ws/v1", additional_headers=headers,
                         open_timeout=6, close_timeout=2, max_size=500000) as socket:
                socket.send(json.dumps([{"id": "stock-lab-observation"}, {"type": channel, "codes": [symbol]}]))
                end = time.monotonic() + 10
                ack = False
                while time.monotonic() < end:
                    try:
                        message = json.loads(socket.recv(timeout=max(.01, end - time.monotonic())))
                    except TimeoutError:
                        break
                    if message.get("type") == "subscriptions":
                        ack = topic in (message.get("subscribed") or [])
                        if not ack:
                            raise TossError("trade-ws", 101, "subscription-unconfirmed")
                    if ack and message.get("topic") == topic and message.get("type") == "message":
                        tick = message.get("data") or {}
                        if all(tick.get(k) is not None for k in ("price", "volume", "timestamp", "currency")):
                            return {"subscribed": True, "tick": tick, "received_at": now()}
                return {"subscribed": ack, "tick": None, "received_at": now()}
        except TossError:
            raise
        except Exception as exc:
            raise TossError("trade-ws", getattr(getattr(exc, "response", None), "status_code", None),
                            "websocket-unavailable") from None
        finally:
            self._ws_lock.release()

    def read(self, kind, *, path_args=None, **params):
        template = ROUTES[kind]
        path_args = path_args or {}
        if set(path_args) != set(re.findall(r"{(\w+)}", template)):
            raise ValueError("조회 경로 인자 오류")
        if any(not re.fullmatch(PARAMETERS[k], str(v)) for k, v in path_args.items()):
            raise ValueError("조회 경로 값 오류")
        with self._lock:
            data, audit = self._request("GET", kind, template.format(**path_args), params=params, headers=self._bearer())
            if not isinstance(data.get("result"), (list, dict)):
                raise TossError(kind, 200, "unexpected-response", audit["request_id"])
            return data["result"], audit
