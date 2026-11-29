# build_auto_market_memo 분리 (2026-11-30)

- 사용자 11-30 06:39 KST 결정 5번(남은 큰 함수, 핵심 판정 함수 작업과 별도 PR). 기준 BASE `af5a9b1b`.
- `stock_lab_core/market_memo.build_auto_market_memo` 349→32줄. 두 갈래를 그대로 옮김:
  - `_build_report_context_memo`(149줄): 지금 쓰는 시황 본문(report_context 있을 때).
  - `_build_legacy_auto_memo`(182줄): 예전 붙여넣기 초안(report_context 없을 때).
  - 남은 본체: 입력 정리·뉴스 선별·갈래 선택.
- 문구·순서·값은 바꾸지 않았다. 점수·판정·게이트·캐시 TTL 무관.

## 검증

| 항목 | 결과 |
|---|---|
| 원본 대조 | 보고서·시황 테스트 1,798개가 부르는 호출 101건(시황 본문 60건)마다 BASE 함수와 현재 함수를 같은 입력으로 실행: 차이 0. 매번 달라지는 꼬리말의 생성ID·실제 생성시각만 제외(같은 함수를 두 번 불러도 다름) |
| 음성 대조 | 두 갈래의 제목 한 줄씩을 일부러 바꾸면 100건 모두 차이 검출 |
| 발견·수정 | 첫 초안에서 옛 함수 안의 지역 import(`records`)가 새 함수에 없어 시황 본문 60건이 NameError → import 추가 후 0건. 같은 실수를 막는 테스트(`tests/test_market_memo_split.py`, 정의 안 된 이름 검사) 추가, 빼면 실패 확인 |
| 보고서·시황 테스트 | 1,798 통과 |
| 전체 | 12265 통과/실패0/skip1(py3.11) |
| 운영 | (병합 후 기록) |

- 도구: `scripts/report_sections_parity/memo_diff.py`(pytest 플러그인).
