"""Fetch Korean stock daily bars (Naver fchart) and DART earnings-disclosure dates for the individual-stock study.

Research only. Run on the user's PC (Naver/DART are not reachable from the cloud). The DART key is read from
.streamlit/secrets.toml (`dart_api_key`) and is never printed, logged or written to any output file.
  python scripts/fetch_kr_stocks_naver_dart.py            # writes docs/research/individual_stocks_20261129/kr/
Never overwrites an existing manifest. Protocol: docs/maintenance/20261129_individual_stocks_protocol.md
"""

from __future__ import annotations

from datetime import datetime, timezone
import csv
import hashlib
import io
import json
from pathlib import Path
import re
import time
import xml.etree.ElementTree as ET
import zipfile

import requests

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "docs/research/individual_stocks_20261129"
OUT = BASE / "kr"
CUTOFF = "20261127"
NAVER = "https://fchart.stock.naver.com/sise.nhn?symbol={code}&timeframe=day&count=6000&requestType=0"
EARNINGS_WORDS = ("영업(잠정)실적", "잠정실적", "영업실적등에대한전망", "매출액또는손익구조")
REGULAR_WORDS = ("사업보고서", "반기보고서", "분기보고서")


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def kr_codes() -> list[str]:
    u = json.loads((BASE / "universe.json").read_text(encoding="utf-8"))
    return sorted(k for k, v in u.items() if k[:1].isdigit() and v.get("quoteType") == "EQUITY")


def dart_key() -> str | None:
    import os
    p = Path(os.environ.get("STOCK_LAB_SECRETS", ROOT / ".streamlit/secrets.toml"))
    if not p.exists():
        return None
    m = re.search(r'^\s*dart_api_key\s*=\s*"([^"]+)"', p.read_text(encoding="utf-8"), re.M)
    return m.group(1) if m and "replace" not in m.group(1) else None


def fetch_naver(code: str) -> dict:
    r = requests.get(NAVER.format(code=code), timeout=30, headers={"User-Agent": "Mozilla/5.0"})
    raw = r.content
    (OUT / "naver" / f"{code}.xml").write_bytes(raw)
    text = raw.decode("euc-kr", errors="replace")
    rows, bad = [], []
    for item in re.findall(r'<item data="([^"]+)"', text):
        parts = item.split("|")
        if len(parts) != 6:
            bad.append(item)
            continue
        if parts[0] > CUTOFF:
            continue
        rows.append(parts)
    zero = [p[0] for p in rows if any(x in ("", "0") for x in p[1:5])]
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["Date", "Open", "High", "Low", "Close", "Volume"])
    for p in rows:
        w.writerow([f"{p[0][:4]}-{p[0][4:6]}-{p[0][6:]}"] + p[1:])
    data = buf.getvalue().encode()
    (OUT / "naver" / f"{code}.csv").write_bytes(data)
    return dict(http_status=r.status_code, rows=len(rows), first=rows[0][0] if rows else None,
                last=rows[-1][0] if rows else None, zero_price_dates=zero, malformed=len(bad),
                sha256_xml=sha(raw), sha256_csv=sha(data))


def corp_codes(key: str) -> dict:
    r = requests.get("https://opendart.fss.or.kr/api/corpCode.xml", params={"crtfc_key": key}, timeout=60)
    z = zipfile.ZipFile(io.BytesIO(r.content))
    root = ET.fromstring(z.read(z.namelist()[0]))
    return {(e.findtext("stock_code") or "").strip(): e.findtext("corp_code") for e in root.iter("list")
            if (e.findtext("stock_code") or "").strip()}


def dart_list(key: str, corp: str, kind: str) -> tuple[list[dict], str]:
    out, page = [], 1
    while True:
        r = requests.get("https://opendart.fss.or.kr/api/list.json", timeout=30, params=dict(
            crtfc_key=key, corp_code=corp, bgn_de="20100101", end_de=CUTOFF, pblntf_ty=kind,
            page_no=page, page_count=100))
        j = r.json()
        status = j.get("status")
        if status == "013":          # no data
            return out, "no_data"
        if status != "000":
            return out, f"status_{status}"
        out += j.get("list", [])
        if page >= int(j.get("total_page", 1)):
            return out, "ok"
        page += 1
        time.sleep(0.15)


def main():
    if (OUT / "manifest.json").exists():
        raise SystemExit("manifest exists; never overwrite")
    (OUT / "naver").mkdir(parents=True, exist_ok=True)
    codes = kr_codes()
    man = dict(fetched_at_utc=datetime.now(timezone.utc).isoformat(timespec="seconds"), cutoff_inclusive=CUTOFF,
               naver_url_pattern=NAVER, naver={}, dart=dict(status="미연결"))
    for c in codes:
        try:
            man["naver"][c] = fetch_naver(c)
        except Exception as e:  # recorded, never filled
            man["naver"][c] = dict(error=type(e).__name__)
        time.sleep(0.3)
    key = dart_key()
    if key:
        try:
            cc = corp_codes(key)
            rows, per = [], {}
            for c in codes:
                corp = cc.get(c)
                if not corp:
                    per[c] = "corp_code 없음"
                    continue
                states = []
                for kind, words in (("A", REGULAR_WORDS), ("I", EARNINGS_WORDS)):
                    items, st = dart_list(key, corp, kind)
                    states.append(f"{kind}:{st}:{len(items)}")
                    for it in items:
                        name = re.sub(r"\s", "", it.get("report_nm", ""))
                        if any(w in name for w in words):
                            rows.append(dict(code=c, kind="regular" if kind == "A" else "exchange_earnings",
                                             rcept_dt=it.get("rcept_dt"), rcept_no=it.get("rcept_no"),
                                             report_nm=it.get("report_nm")))
                per[c] = " ".join(states)
            buf = io.StringIO()
            w = csv.DictWriter(buf, fieldnames=["code", "kind", "rcept_dt", "rcept_no", "report_nm"], lineterminator="\n")
            w.writeheader()
            w.writerows(sorted(rows, key=lambda r: (r["code"], r["rcept_dt"], r["rcept_no"])))
            data = buf.getvalue().encode("utf-8")
            (OUT / "dart_earnings_dates.csv").write_bytes(data)
            man["dart"] = dict(status="ok", rows=len(rows), per_code=per, sha256_csv=sha(data),
                               words=dict(regular=REGULAR_WORDS, exchange=EARNINGS_WORDS))
        except Exception as e:
            man["dart"] = dict(status="실패", error=type(e).__name__)
    (OUT / "manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    ok = sum("rows" in v and v["rows"] > 0 for v in man["naver"].values())
    print(f"naver ok {ok}/{len(codes)}; dart {man['dart']['status']} rows={man['dart'].get('rows')}")


if __name__ == "__main__":
    main()
