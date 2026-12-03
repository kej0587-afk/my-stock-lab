"""Owner-only Streamlit controls for Toss Securities."""
import os

import streamlit as st

from stock_lab_core.toss_market import MarketClient, TossError, is_owner


def pc_enabled():
    return os.environ.get("STOCK_LAB_TOSS_PC_ENABLED") == "1"


def allowed(mode, email):
    if mode != "google":
        return False
    return is_owner(mode, getattr(st.user, "is_logged_in", False), getattr(st.user, "email_verified", False),
                    email, st.secrets.get("TOSS_OWNER_EMAIL"))


@st.cache_resource(show_spinner=False)
def _client(owner, key_id):
    return MarketClient(key_id, st.secrets["toss"]["client_secret"])


def connection(mode, email):
    if not pc_enabled() or not allowed(mode, email):
        return None
    cfg = st.secrets.get("toss", {})
    if not cfg.get("client_id") or not cfg.get("client_secret"):
        st.warning("운영 환경의 토스 인증 설정 미확인")
        return None
    return _client(email, cfg["client_id"])


def render_connection(mode, email):
    if not allowed(mode, email):
        return
    if not pc_enabled():
        st.caption("토스 조회는 허용된 PC에서 검증 중입니다. 이 환경의 연결은 보류 중입니다.")
        return
    client = connection(mode, email)
    if client is None:
        return
    st.caption("명의자 전용 · 토스증권 공식 Open API · 시세 읽기 전용")
    if st.button("토스 연결 및 삼성전자 시세 확인", key="toss_owner_connect"):
        try:
            client.connect()
            prices, audit = client.read("prices", symbols="005930")
            if not isinstance(prices, list) or not prices or prices[0].get("symbol") != "005930" or not all(
                    prices[0].get(k) for k in ("lastPrice", "currency", "timestamp")):
                raise TossError("prices", 200, "unexpected-response", audit["request_id"])
            st.session_state["toss_probe"] = {"owner": email, "price": prices[0], "audit": audit}
        except TossError as error:
            st.session_state["toss_probe"] = {"owner": email, "error": str(error)}
    state = st.session_state.get("toss_probe", {})
    if state.get("owner") == email:
        if "error" in state:
            st.warning("토스 권한·접속 미확인 · " + state["error"])
        else:
            p, a = state["price"], state["audit"]
            st.success(f"토스 시세 수신 · 삼성전자 {p['lastPrice']} {p['currency']} · 가격시각 {p['timestamp']}")
            st.caption(f"prices · HTTP 200 · 조회 {a['at']} · 요청 ID {a['request_id'] or '미제공'}")


def render_surface(surface, mode, owner, *, ticker="", get_snapshot=None, jump=None):
    if not pc_enabled() or not allowed(mode, owner):
        return
    if not st.session_state.get("toss_probe", {}).get("price"):
        return
    from stock_lab_core import toss_workspace
    try:
        if surface == "money":
            toss_workspace.render(mode, owner, get_snapshot, jump)
        elif surface == "precision":
            with st.expander("토스 표시용 차트·체결"):
                toss_workspace.chart(mode, owner, ticker, "precision")
        else:
            toss_workspace.summary(mode, owner)
    except (ValueError, KeyError, TypeError, IndexError, AttributeError):
        st.warning("토스 관찰 화면의 자료 형식 미확인 · 기존 분석은 계속 사용할 수 있습니다.")
