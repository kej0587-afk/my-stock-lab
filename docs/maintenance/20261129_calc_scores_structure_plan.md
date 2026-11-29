# `calc_scores_and_decision` 구조 설계·의존성 분석·검증계획 (v2, 설계만 승인됨)

- 2026-11-29 KST 작성(v1), 같은 날 v2 보강. main `c01a212e` 기준(`app.py:16542`, 476줄, AST).
- 사용자 결정(11-29 22:26 KST): **구조 설계·의존성 분석·분리 순서·검증계획까지만 승인. 실제 함수 분리는 미승인.**
  이 문서를 검토한 뒤 분리 여부를 결정한다. 그 전까지 코드는 바꾸지 않는다.
- 투자점수·판정코드·시장방어·월적립 배율·레버리지 L3·실행게이트·실행가능액·캐시 유효기간은 어떤 단계에서도 바꾸지 않는다.

## 1. 책임 구분: 한 종목이 판정되기까지

`calc_scores_and_decision`은 다섯 책임 중 **앞의 셋과 넷째의 일부**만 맡는다. 실행게이트와 월적립 금액은 이미 바깥 모듈에 있고,
이번 설계에서 위치를 옮기지 않는다(검증 대상에만 포함).

| # | 책임 | 지금 위치 | 핵심 출력 |
|---|---|---|---|
| R1 | **후보 품질**(재무·기술 점수 → 등급) | `calc_scores` 안: `classify_candidate_grade`(decision_engine), `score_main_entry`, 재무점수는 인자 `fin_score`로 들어옴(`build_fin_judgements`→`calc_weighted_fin_total`, 별도 리팩토링 중) | `grade`, `t_score`, `tech_total`, `adj_tech_score`, `main_score` |
| R2 | **기술적 타점**(가격·지표·구조·진입신호) | `calc_scores` 안: `prepare_decision_price_inputs`, `prepare_decision_technical_inputs`, `build_tactical_price_context`, `build_breakdown_risk_flags`, `build_rr_context`, `build_decision_smc_context`, `build_entry_signal_context`, `build_structure_damage_context` | `trend`·`rsi_now`·`current_dd`·`is_*_entry`·`_entry_risk_code`·RR 목표/손절 등 약 90개 지역값 |
| R3 | **투자판정**(판정코드 선택·우선순위) | `calc_scores` 안 분기: `select_free_mode_decision`(체험) / `select_portfolio_priority_decision` → 없으면 `select_portfolio_followup_decision`(개인), 그 뒤 `finalize_decision_sizing`·`mark_macro_unknown_reasons` | `decision_outcome`(label·color·code·group·reasons) |
| R4 | **실행게이트** | 바깥: `_compute_summary_item`에서 `apply_precision_mtf_decision_guard`·레버리지 덮어쓰기 → `execution_gate.build_execution_gate`/`apply_execution_gate_columns`, `execution_readiness` | 게이트 상태(허용/대기/차단/DATA_CHECK)·사유 |
| R5 | **금액 산정** | 일부 안: `build_position_management_context`의 `buy_amount`, `finalize_decision_sizing`의 `sizing_hint`(DATA_ERROR면 0). 나머지 바깥: `monthly_execution.four_amounts/standard_amounts`, `decision_record.engine_monthly_multiplier`, `monthly_rebalance`, `leverage_stage.resolve_leverage_stage`(L3) | `buy_amt`, `sizing_hint`, 월 계획·실행가능액·월적립 배율 |

## 2. 단계별 입력·출력·호출 순서·부수효과 (현재 코드 그대로)

호출 순서는 아래 번호 순서로 고정되어 있다. 분리해도 이 순서는 바꾸지 않는다.

| 순서 | 단계(현재 줄 범위) | 입력 | 출력(지역변수) | 부수효과·숨은 입력 |
|---|---|---|---|---|
| 0 | 런타임 입력 해석(16548–16560) | `_macro_penalty`, `_final_macro_risk`, `_total_eval`, 이름·티커·자산군 | `_mp`, `_fmr`, `_te`, `macro_risk_observed`, `macro_missing_components`, 정규화된 `ticker/name/is_etf/asset_class` | **전역 읽기**: 인자가 None이면 `globals()`의 `macro_penalty/final_macro_risk/total_eval`, 매크로 결측이면 `_APP_MACRO_STATUS` 또는 `st.session_state["_app_macro_status"]` |
| 1 | 가격 입력(16562–16582) | `df`, `live_price`, `_live_indicator_context` | `df`(실시간가 반영본), `last/prev`, `cur_p`, `day_ret` 계열, `indicator_data_issue` | 지표 재계산(`build_indicators`). 외부 조회 없음 |
| 2 | 실시간 반등 문구(16583) | KR 상장 여부 | `live_rebound_*` 4개 | **현재 시각** 사용(장전·장중 구분) |
| 3 | 가격 이력·기술 점수(16588–16611) | `df/last/prev/ticker/asset_class` | `trend`, `rsi_now`, `rs_*`, `tech_total` 등 | `get_rs_score/get_rs_slope`가 **벤치마크 가격 캐시** 사용 |
| 4 | 전술 가격·급락 플래그(16612–16639) | 위 값 | 이평·거래량, `is_live_gap_shock`, `is_single_day_breakdown` | 없음 |
| 5 | **R1** 점수·등급(16640–16653) | `trend, macd, rsi, day_ret, vol_ratio, rs_s, mfi_s, rs_slope_s, _mp, fin_score, is_etf` | `main_score`, `adj_tech_score`, `grade`, `t_score`, `safety_state`, `macro_state` | 없음 |
| 6 | RR·52주·섹터·SMC(16656–16692) | `df`, 레벨 | `rr_*` 12개, `is_52w_breakout`, `sector_flow_state`, SMC 10개 | `get_auto_benchmark_info`·`get_sector_flow_state`: **캐시된 외부 자료**(오늘점검은 선제 캐싱) |
| 7 | 포지션 관리(16694–16743) | `user_total_asset/curr_w/targ_w`, `_cash_available/_reserve_available`, `_te`, 가격값 | `eff_total`, `curr_w`, `targ_w`, **`buy_amount`**, `weight_gap`, `effective_bucket`, 레버리지·핵심 DCA 플래그, `core_dca_rate` | 없음(금액은 여기서 처음 계산) |
| 8 | 진입신호(16745–16812) | 이평·수익률·MACD | `is_early_entry`, `is_breakout_*`, `is_quality_recovery_*`, `is_structure_damage_entry_risk` 등 27개 | 없음 |
| 9 | 구조훼손(16814–16846) | 위 값 | `_entry_risk_code/label`, `_holding_risk_code/label`, `_sd_reasons_t`, `is_capitulation_selloff` | 없음 |
| 10 | **R3** 분기(16848–16996) | 위 값 40~50개를 키워드 인자로 | `decision_outcome` | 없음 |
| 11 | 최종화(16997–17009) | `decision_outcome`, `safety_state`, `buy_amount`, `indicator_data_issue` 등 | `decision_outcome`, `dec`, `col`, **`buy_amount`**(DATA_ERROR면 0), **`sizing_hint`** | 없음 |
| 12 | 매크로 미확인 표시(17010) | `macro_state` | 사유에 매크로 미확인 추가 | 없음 |
| 13 | 관찰 기록(17014) | `locals()` 전체 | `_observation_sink` 갱신 | **인자 dict 변경**(분기 추적, ZIP14 재생에 사용) |
| 14 | 결과 조립(17017) | `locals()` 전체 | 반환 dict(키 순서 고정) | `build_decision_result`가 **지역변수 82개 이상을 이름으로 읽음** |

- 부수효과는 3가지뿐이다: 전역·세션 매크로 읽기(0), 캐시된 벤치마크·섹터 자료 읽기(3·6), 관찰 sink 갱신(13).
  DB 쓰기·`session_state` 쓰기·네트워크 직접 호출은 없다. 분리 후에도 이 목록이 늘어나면 안 된다(검증 V5).

## 3. 판정코드 우선순위와 하드차단 유지 방법

현재 우선순위는 **코드의 호출 순서 자체**로 정해진다. 분리 설계는 이 순서를 데이터로 바꾸지 않고 그대로 둔다.

1. **데이터 오류가 최우선**: `finalize_decision_sizing`에서 `indicator_data_issue`가 있으면 앞의 어떤 판정도 `DATA_ERROR`로 덮고 금액 0.
2. **개인모드**: `select_portfolio_priority_decision`이 먼저 실행된다. 급락·구조훼손·레버리지 일간 급락·목표 0 보유 등 방어 코드가 여기 모여 있고,
   **값이 있으면 후속 분기는 실행되지 않는다**(early return). 없을 때만 `select_portfolio_followup_decision`(상승추세·눌림·돌파·DCA 대기 등)이 실행된다.
   하드차단 코드(`HARD_BLOCK_*`: 볼린저 상단·MFI 과열·재무 F·비중 초과·목표 충족·매크로 STORM)는 판정 문구 → 코드 변환표(`decision_engine`)로 정해지고,
   게이트는 이를 '하드차단 우선'으로 처리한다(`execution_gate`). 코드별로 어느 분기에서 나오는지는 V3 사례표를 만들 때 표로 고정한다(이번 문서에서는 미작성).
3. **최종화 덮어쓰기 순서**: 안전관리자(`apply_safety_state_override`) → 보유 종목 문구 변환(`translate_new_entry_decision_for_holding`)
   → 비핵심 패닉 범위 제한(`enforce_non_core_panic_scope`) → 데이터 오류 → 매크로 미확인 사유 표시.
4. **바깥 덮어쓰기**(R4, 이번 범위 밖): 상위시간대 손상(`MTF_DAMAGE_NO_ADD`) → 레버리지 대시보드·정밀 덮어쓰기 → 실행게이트.
   게이트는 `decision_code_sets`의 `EXECUTION_BLOCK_CODES`/`EXECUTION_WAIT_CODES`로 판정코드를 읽는다.

유지 방법:
- 분기 함수 세 개와 최종화 함수의 **본문은 수정 금지**(이미 별도 모듈). 분리는 `calc_scores` 안의 배선만 바꾼다.
- `decision_code_sets`·`decision_priority`·`decision_followup`·`decision_policies`·`decision_finalization`·`decision_engine`의 AST가
  기준 커밋과 같아야 병합한다(검증 V5).
- 하드차단 코드별 고정 사례표를 만든다: `HARD_BLOCK_*`(재무 F·비중 초과·목표 충족·매크로 STORM), `OVERHEAT_HARD_BLOCK_CODES` 2종, `DEFENSE_CODES` 18종, `DATA_ERROR`, 매크로 미확인.
  각 코드가 나오는 최소 입력과, 그 입력에 매수 신호를 겹친 입력(예: 돌파 + 재무 F) 둘 다에서 **차단 코드가 이긴다**는 것을 분리 전후로 확인한다(V3).

## 4. 분리 설계 (승인 시, 단계별)

| 단계 | 내용 | 줄 변화(예상) | 롤백 기준 |
|---|---|---:|---|
| S1 | `locals()` 의존 제거(안전장치): `build_decision_result`·`capture_decision_branch_trace`가 읽는 키 목록을 상수로 고정하고, 함수 끝에서 그 키만 담은 명시 dict를 넘긴다. 키가 지역변수와 어긋나면 테스트가 실패 | 0 | V1~V6 중 하나라도 차이 |
| S2 | 분기 인자 묶음: 세 분기 함수에 `inspect.signature`로 명시 dict에서 인자를 골라 넘김(관찰 sink가 이미 쓰는 방식) | 약 −130 | 같음. 인자 누락은 TypeError로 즉시 드러남 |
| S3 | 0단계(런타임 입력 해석·이름 정규화) → `decision_inputs.normalize_decision_identity`. 전역·세션 읽기 위치는 그대로 | 약 −20 | 같음 |
| S4 | 1~9단계 펼치기를 단계별 `ctx` dict 갱신으로 바꿈(각 helper 그대로). R1/R2/R5(금액 일부)가 함수 단위로 보이게 됨 | 약 −150 | 같음 |
| S5 | 최종 함수는 "입력 해석 → 타점(R2) → 품질(R1) → 판정(R3) → 최종화 → 결과" 조율자. 목표 120줄 이하 | — | 같음 |

- 단계마다 PR 하나, 병합 → Reboot → 운영 확인 후 다음 단계. 한 PR에 두 단계를 넣지 않는다.
- 시그니처·반환 dict 키·키 순서·예외 동작 유지. 호출하는 5곳(`_compute_summary_item`, `build_swing_system_df`,
  공개 데모, 인쇄 리포트 2곳)은 수정하지 않는다.
- **롤백**: 운영에서 오늘점검 판정·게이트·금액 열이 같은 입력 재생(V4)과 다르거나 예외가 생기면 그 PR을 즉시 revert(`git revert`, main 재배포),
  원인을 문서에 기록하고 다음 단계는 멈춘다. 운영 확인 전 다음 단계 PR은 만들지 않는다.

## 5. 동일 입력 완전 동등성 검증 (각 단계 병합 조건)

비교 대상 필드: 점수(`tech_total`, `t_score`, `adj`, `grade`, `fin_score`) · 판정(`decision_code`, `dec`, `col`, `decision_group`,
`decision_reasons` 순서 포함) · 금액(`buy_amt`, `sizing_hint`, `effective_total_asset`, `weight_gap`) · 반환 dict 전체 키·값·순서
· 그리고 바깥 단계 결과(실행게이트 상태·사유, 실행가능액(`four_amounts`), 월적립 배율(`engine_monthly_multiplier`), L3 단계).

| # | 검증 | 통과 기준 |
|---|---|---|
| V1 | 기존 고정 테스트: `check_refactor.py --scope decision`(현재 1,674건)과 전체 스위트 | 실패 0. `test_decision_golden_snapshot` 스냅숏 **갱신 금지** |
| V2 | 직접 대조: 기준 커밋 함수 원문을 `git show`로 읽어 같은 이름공간에서 실행, 고정 시드 합성 입력 1만 건(ETF/개별주/레버리지/TDF, 보유·미보유, 체험·개인, 매크로 결측/STORM/CAUTION/NORMAL, 실시간가 유무, 짧은 이력, 지표 결측)과 경계값 ±1틱 표 | 반환 dict 완전 동일(NaN끼리 같음), 예외도 같은 종류 |
| V3 | 하드차단·우선순위 사례표(3절) | 모든 사례에서 차단 코드가 이기고 전후 동일 |
| V4 | 실제 운영 입력 재생: 보관된 오늘점검 원입력(ZIP14, 개인 캐시·Git 제외)으로 두 버전을 오프라인 실행해 **판정 → 게이트 → 실행가능액 → 월적립 배율 → L3**까지 이어서 계산 | 104행 전 필드 차이 0. 분기 추적(`capture_decision_branch_trace`)도 동일 |
| V5 | 경계 확인: `decision_*` 모듈·`decision_code_sets`·점수/임계값 상수 AST가 기준과 같음. 부수효과 목록(2절)이 늘지 않음(전역·세션 읽기 위치 동일, 쓰기 없음) | AST 동일 |
| V6 | 음성 대조: 등급 경계 하나, 하드차단 조건 하나를 일부러 바꾸면 V2·V3·V4가 실패 | 실패해야 통과 |
| V7 | 운영 확인: 병합 전 오늘점검 핵심 16열 저장 → 병합·Reboot → 새 계산. 외부 시세 차이는 V4로만 판정하고 운영 비교는 표시·오류 확인용 | 예외 0, 열 구성 동일 |

## 6. 결정 요청

- 위 설계로 S1부터 실제 분리를 진행할지 결정해 주세요. 승인 전에는 S1(안전장치)도 진행하지 않습니다.
- 승인 시 예상: PR 5개, 단계마다 V1~V7과 HANDOFF 기록.
