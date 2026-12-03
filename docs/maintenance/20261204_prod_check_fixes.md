# 2026-12-04 production check after PR #214: two fixes

Production check of fb297099 on 3insky.streamlit.app, 2026-12-04 01:04–01:30 KST. No manual reboot was
done; the app had auto-deployed from main. The full check report stays outside Git
(`cache/20261204_prod_check/report.txt`).

## 1. Stale module after auto-deploy (precision page TypeError)

- Seen 01:06 KST: every 정밀관측소 view stopped at `render_pre_buy_final_check_panel` →
  `render_final_check_heading(..., rows=rows)` with a TypeError.
- Cause: auto-deploy reruns the new `app.py` but keeps already-imported `stock_lab_core` modules.
  PR #214 added `rows=` to `precision_final_check_view.render_final_check_heading`. The running
  process still had the old signature. `precision_build` / `report_build` reported
  `restart_required: False`, because this module is not in their lists.
- Fix: `report_build.stale_registered_modules()` compares every module registered via
  `register_loaded_source` against its file on disk. The disk hash is cached by mtime and size,
  and the check takes about 16 ms per rerun for 264 modules locally. `app.py` shows a Reboot banner
  right after login when any module is stale.
- Remedy for the incident itself: share.streamlit.io → Reboot app.

## 2. Watchlist identity: ETFs matched each other through generic words

- Seen 01:21 KST: the precision page said IBB was "이미 전광판에 등록된 종목입니다" while IBB was not
  in the watchlist.
- Cause: `_security_identity_keys` took every capitalised word in a name as a ticker. Unrelated
  products then shared keys: `ETF` (XLV, EWZ, BITX, IBB, SCHD), `SPDR`, `MSCI`, `NASDAQ`, and also
  `TIGER` (418660.KS, 160580.KS, 0117V0.KS, 139220.KS, 396500.KS) and `KODEX`. The precision page
  then "refreshes" the first matching watchlist entry with the viewed security and persists it. Viewing a
  non-registered ETF therefore replaced another registered entry in the DB.
- Observed effect: opening SCHD (01:06) replaced the XLV entry, and the 01:10 오늘점검 calculation
  ran with SCHD instead of XLV. XLV (01:18), IBB (01:21) and XLV again (01:24) changed the same slot.
  The 전광판 list at 01:25 again matches the earlier list (XLV present, SCHD/IBB absent; 92 items).
- Fix: only a parenthesised symbol `(XLV)`, a name that is itself a symbol (`BRK.B`) or a 6-digit
  KR code counts as an embedded ticker. Test: `tests/test_security_identity_match.py`. Three of its
  cases fail on fb297099. Across 30 real watchlist names, the fix removes 15 false matches and keeps
  every self-match.
- No score, weight, gate or buy condition changed.

## Verification

- `python scripts/check_refactor.py --scope all`: 1 failed / 2554 passed both before (fb297099) and
  after. The failure is `test_no_other_app_function_changed`. The same 11 pinned functions differ on
  fb297099 and on this branch; this branch adds none.
- New tests: `tests/test_stale_registered_modules.py`, `tests/test_security_identity_match.py` (14 passed).
- Not yet verified in production: needs merge + Reboot, then open IBB / XLV in 정밀관측소 and
  confirm 관심종목 관리 shows "전광판에 등록" for IBB and the 전광판 list is unchanged.
