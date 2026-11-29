# 2026-11-29 테마 종목 흐름 차트·투자유형 분리 / 오늘점검 고정테스트 복구

## 변경
- `render_image_theme_flow_section` 421→306줄. 하위테마 점수 막대·로테이션 산점도·종목 TOP20 막대와
  투자유형 분류(`_classify_stock_type`)를 `stock_lab_core/theme_flow_view.py`의 순수 함수
  `build_theme_score_bar`, `build_theme_rotation_scatter`, `build_theme_stock_bar`, `classify_theme_stock_type`로 이동.
  문장·색·임계값(0.85/0.30/0.05/20/10/-0.5)·정렬·hover 문구 그대로. 점수·판정·금액·TTL 무관.
- 앱 import 가드는 새 이름까지 확인해 Cloud에 옛 모듈이 남아 있으면 한 번 reload(기존 방식 유지).
- 테스트 `tests/test_theme_flow_figures.py`: 294a93e9 렌더러의 원래 문장을 그대로 실행한 결과와 Plotly JSON·라벨·예외까지 비교,
  경계값/결측/inf/빈 표 포함. 원문장 복원 후 렌더러 AST 동일, 다른 앱 함수 AST 동일. 일부러 색 1개·`>=20`을 바꾸면 실패(음성대조).
  기존 테마 고정검사(`inline_theme_selection`)는 이 복원을 먼저 적용. `check_refactor --scope report`에 추가.

## 발견·수정 (테스트만)
- `tests/test_today_queue_view_refactor.py` 34건이 e8f65f0e(검토ZIP 원입력, 11-29 13:35)부터 main에서 실패하고 있었음.
  원인: 승인된 변경으로 검토ZIP 콜백에 `original_summary=original_observation_input`이 붙었는데, 이 고정검사의 실행 조각에는 그 변수가 없음(NameError).
  앱 오류 아님. 새 연결의 정확한 형태는 `test_overview_table_reuse`가 이미 검사하므로, 이 조각에서는 그 한 표현만 이전 형태로 되돌려
  값·행순서·CSV·콜백 순서 비교를 계속함. 0facaf3d 통과 → e8f65f0e~294a93e9 실패 → 수정 후 39통과로 확인.

## 검증
- report 범위 전 208 통과(56.1초) → 후 218 통과(54.5초, 새 10건 포함), 실패0.
- decision 범위 전 1674 통과(157.9초) → 후 1674 통과(156.0초), 실패0.
- 테마/요약/대시보드/py3.11 문법 관련 76 통과. app.py를 git 기준과 비교하는 42개 파일 2177 통과·34 실패(위 기존 실패, 수정 후 통과).
- 전체 suite(클라우드 py3.11): 12117 통과·실패0·skip1(770.9초, 18 subtests 통과).
- 운영 화면 확인: 이번 스레드에서 사용자 PC 내장 브라우저가 연결되지 않고 클라우드에서 Streamlit 접속이 막혀 **미확인**.
  확인 방법: 돈흐름 → 테마 원자료 → 분석 실행/새로고침 → 하위테마 요약 두 차트, 종목별 흐름 막대·유형 열이 그대로 나오는지.
