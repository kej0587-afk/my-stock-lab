# calc_scores_and_decision S1: `locals()` 제거 · 명시 문맥 (2026-11-30)

- 사용자 11-30 06:39 KST 결정 3번(S1~S5 조건부 승인, 단계마다 V1~V7). 설계: [20261129_calc_scores_structure_plan.md](20261129_calc_scores_structure_plan.md).
- 기준 커밋 BASE `a8228d00`(main, S1 전). 투자점수·판정·게이트·시장방어·월적립·L3·실행가능액·캐시 TTL 불변.

## 바꾼 것

- `calc_scores_and_decision` 끝의 `capture_decision_branch_trace(locals())`, `build_decision_result(locals())`를
  `_decision_context = checked_decision_context({...123개 이름...})` 하나로 바꿈. 값 계산·순서·분기는 그대로.
- 새 `stock_lab_core/decision_context.py`: 결과 조립이 읽는 82개(`DECISION_RESULT_CONTEXT_KEYS`), 분기 추적이 읽는
  80개(`DECISION_TRACE_CONTEXT_KEYS`)를 고정. 이름이 하나라도 빠지거나 더 있으면 `KeyError`(코드 오류이지 자료 상태가 아님).
  - 예전에는 지역변수 이름이 바뀌면 결과 조립은 예외, 분기 추적은 조용히 `capture_unavailable`로 꺼질 수 있었다. 이제는 테스트와 실행 둘 다에서 바로 드러난다.
- 정밀관측소 모듈 버전 표시(`get_precision_build_info`)에 새 모듈 등록.
- 옛 AST 계약 테스트용 되돌림 함수 `before_explicit_context`(tests/decision_observation_ast_contract.py) 추가.

## 검증 (V1~V7)

| 항목 | 내용 | 결과 |
|---|---|---|
| V1 | `check_refactor --scope decision`, 전체 스위트, 골든 스냅숏 갱신 없음 | 결정 1,674 통과, 전체 12290통과/실패0/skip1(py3.11, AST 고정목록에 검토 함수 2개 추가 후) |
| V2 | BASE 함수 원문을 같은 이름공간에서 실행, 고정 시드 1만 건(ETF/개별주/레버리지/코어 ETF, 보유·미보유, 자유·개인, 매크로 None/NaN/0/1.499/1.5/4.499/4.5/6, 실시간가 없음·적용·0.5배 넘는 갭 거부, 2~400일 이력, 지표 손상) | 반환 dict 전체·키 순서·예외·분기 추적 모두 동일 |
| V3 | 강한 상승 신호(NEW_ENTRY_LEADER) 프레임에 재무 F·비중초과·목표도달·목표0 보유·STORM 보유·매크로 결측·DATA_ERROR(보유/미보유)·코어 ETF STORM·레버리지 보유를 겹침 | 11건 모두 차단 코드가 이기고 전후 동일, DATA_ERROR 금액 0, 매크로 결측 표시 `missing` |
| V4 | **원래 계획(보관된 ZIP14 원입력 재생)은 불가.** ZIP14(`14_final_check_replay.csv`)는 최종점검 필드(rsi·dd·비중 등 엔진 *출력*)만 허용 목록으로 담고, 엔진 *입력*(가격 프레임·재무·매크로)은 없다. 운영 분기 추적도 분기 입력만 담는다. 대체: 저장소에 이미 있는 실제 일봉(미국 개별주 Yahoo, 국내 개별주 네이버, 미국·국내 레버리지/지수 ETF) 117종목 × 최근 3년 40거래일 간격 × 계좌 4상황 × 매크로 결측/1.0/4.5, 실제 지표 계산·RS(로컬 벤치마크), 결과로 실행게이트까지 계산(`scripts/calc_scores_parity_replay.py`, 네트워크 차단·새 수집 없음) | 26,016건 차이 0, 예외 0, 판정코드 61종, 게이트 방어우선 17,529·대기/관찰 8,148·실행가능 332·데이터확인 7 |
| V5 | `decision_*`·`market_guard_observation` 파일이 BASE와 바이트 동일, app.py의 엔진은 S1 되돌림 후 AST 동일 | 통과 |
| V4 (실제 운영 입력, 사용자 B안 11-30 09:05 KST) | 회사 PC에서 실제 오늘 점검 엔진 입력을 읽기 전용으로 수집해 변경 전 엔진(BASE)과 S1 엔진을 같은 입력으로 재생. 도구: `stock_lab_core/engine_input_capture.py`(수집), `scripts/replay_engine_inputs.py`(재생). 아래 "실제 입력 재생" 참고 | 클라우드 모의 4종목(SOXL·TQQQ·SPY·122630.KS, 매크로 결측 1건 포함): 누락 0·차이 0, 하위 단계 16개 동일. 음성 대조 4/4 검출, 조회 하나를 지운 캡처는 누락으로 보고. **실제 수집(회사 PC, 2차 09:49 KST): 91종목 누락 0·차이 0, 하위 단계 364개 동일** |
| V6 | 문맥 값 하나(grade)를 일부러 바꾸면 V2·V4가 실패 | V2 실패 확인, V4 대체 72건 전부 차이 검출. 실제 운영 입력(회사 PC, `--negative`): 91건 전부 차이 검출, 누락 0 |
| V7 | 병합 후 Reboot·오늘 점검 새 계산(예외 0, 열 구성 동일) | (병합 후 기록) |

- 월적립 배율·L3: 배율(`core_dca_rate`, `core_dca_context`)은 엔진 반환 dict에 포함되어 V2·V4에서 동일. L3·레버리지 덮어쓰기는 엔진 뒤 `_compute_summary_item`에서 같은 dict로 계산되며 S1은 그 코드를 바꾸지 않았다(V5).

## 실제 입력 재생 (V4, 11-30 B안)

- 켜는 법: `STOCK_LAB_ENGINE_CAPTURE_DIR`를 Git 제외 `cache/` 안 경로로 두고 로컬에서 앱을 실행. 운영(Streamlit Cloud)에는 설정하지 않으므로 운영 동작은 그대로다. 꺼져 있으면 아무것도 감싸지 않는다(테스트).
- 수집 범위(종목마다 pickle 1개, `run_<KST>_<pid>/`):
  - 엔진 입력 전체: 가격 프레임, 준비된 실시간 지표, 매크로 스냅숏, 현금·예비금 스냅숏.
  - 엔진이 밖에서 읽는 값의 결과와 순서: RS·RS 기울기·벤치마크·섹터 흐름·매크로 결측 항목·실시간 반등 문구(시각 의존)·실시간 호가 판정(시각 의존)·계좌 비중/버킷·현금/예비금·표시명.
  - 엔진 반환 dict, 분기 추적.
  - 엔진 뒤 오늘 점검 단계(상위 시간대 가드, 레버리지 덮어쓰기 2개와 그 감시표 조회, 실행 게이트를 담는 판단 흐름)의 입력·출력.
  - `manifest.json`: 수집 시각(UTC·KST), 커밋, 파이썬 버전.
- 부수효과 차단: 수집 중에는 Supabase 쓰기(REST·RPC·storage, 로그인 제외)를 모두 거절하고 `blocked_writes.jsonl`에 방법·경로만 남긴다(값·조회문 없음). 로컬 실행이 운영 저장값을 바꾸지 않게 하기 위함.
- 재생 판정:
  - 완전성: 변경 전 엔진이 캡처된 반환값·분기 추적·하위 단계 출력을 그대로 재현해야 한다. 아니면 입력 누락으로 보고하고 멈춘다(채워 넣지 않음). 분기 추적의 `implementation_id`는 프로세스마다 다시 계산되는 코드 지문(marshal)이라 이 비교에서만 뺀다.
  - 동등성: S1 엔진이 같은 반환값(값·키 순서), 같은 분기 추적, 같은 외부 조회 순서·인자, 같은 하위 단계 출력(L3·판단 흐름·게이트)을 내야 한다.
  - 네트워크 차단, 출력은 요약 JSON만(계좌 값 없음).

### 회사 PC 1차 수집 (11-30 09:44 KST, 코드 5e9075c5)

- 관심 91·보유 11행, 엔진 항목 91개, Supabase 쓰기 차단 기록 0줄.
- 재생: 엔진 차이 0, 하위 단계 364개. 완전성 실패 2건(418660.KS, BITX): 둘 다 레버리지 정밀 덮어쓰기 단계. 원인: 이 단계의 L3 읽기가 5년 일봉(종목·기초축·SPY), 저장된 L3 기록, 이번 달 월적립 계획을 따로 읽는데 수집 목록에 없었음 → 재생 기계의 값이 들어가 캡처와 달라짐. 채우지 않고 수집 범위를 넓혀(`load_price_df`, `load_leverage_dca_record`, `current_month_monthly_plan_krw`) 재수집.
- 운영과 다른 조건(수집 드라이버): 계좌 필터 전체, 돈흐름 자동후보 0건(흐름 스냅숏 미계산), 재무점수 맵 빈 상태에서 시작. 로컬 OAuth가 운영 주소로 돌아가 헤드리스 드라이버로 같은 순서의 로드 후 `get_all_summary(fresh_quotes=True)` 1회.

### 회사 PC 2차 수집 (11-30 09:49 KST, 코드 1979a6ec) — V4 통과

- 같은 드라이버, 최신 secrets. 관심 90·오늘 점검 항목 91·보유 11행, pkl 91개, Supabase 쓰기 차단 기록 0줄. 자료는 회사 PC `cache/today_engine_capture/`에만 있음(Git 제외).
- 재생(`--base a8228d00`): 종료코드 0, 항목 91, **누락 0, 차이 0**, 하위 단계 364개(상위 시간대 가드·레버리지 덮어쓰기 2개·판단 흐름) 동일.
- 게이트: 방어우선 69 · 대기/관찰 20 · 실행가능 1 · 데이터확인 1. 판정코드 26종(STOCK_PANIC_CAUSE_CHECK 17, STOCK_DRAWDOWN_CAUSE_CHECK 10, STOCK_CRISIS_CAUSE_CHECK 8, QUALITY_RECOVERY_WATCH 7, STRUCTURE_DAMAGE_NO_ENTRY 7 등).
- 비교 범위: 엔진 반환 dict 전체(값·키 순서: 점수·판정코드·사유·금액·월적립 배율 포함), 분기 추적(관찰 기록), 엔진의 외부 조회 순서·인자, L3·레버리지 덮어쓰기, 실행 게이트. 부수효과: 수집 중 저장 시도 0건, 재생은 네트워크 차단.
- 한계: 계좌 필터 전체·돈흐름 자동후보 0건·재무점수 맵 빈 상태에서 시작한 로컬 실행이라 운영 화면의 한 시점과 같지는 않다(입력은 실제 운영 데이터).
