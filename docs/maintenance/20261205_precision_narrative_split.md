# 2026-12-05 정밀관측소 종합 해설 함수 분리 (동작 보존 리팩토링)

사용자 재개 지시(12/5 20:41 KST '이어서 진행')에 따라 300줄 넘는 함수 분리를 한 책임씩 다시 시작했다. 시작 main `cb42030a`.

## 대상과 이유

`stock_lab_core/precision_narrative.build_precision_narrative`(347줄)는 정밀관측소 차트 아래 '📖 종합 해설' HTML을 만든다. 외부 조회 없이 이미 계산된 판정 dict만 읽는 순수 함수라, 출력 문자열을 그대로 비교해 동등성을 확인할 수 있다. 판정·점수·금액 계산은 이 함수 밖에 있다.

## 변경

문단별로 9개 함수로 나눴다. 본 함수는 57줄이다.

| 새 함수 | 줄 | 담당 |
|---|---:|---|
| `_conclusion_line` | 12 | 오늘 결론 |
| `_verdict_line` | 18 | 현재 판정·재무 표시 |
| `_technical_line` | 62 | 추세·RSI·%B·MFI·RS·MACD·SQZ |
| `_smc_lines` | 30 | SMC 구조·FVG·실행 해석 |
| `_flow_line` | 44 | 수급·가격 흐름 |
| `_sideways_line` | 17 | 횡보/눌림 품질 |
| `_signal_roles_line` | 17 | 신호 정리 |
| `_entry_hint` | 68 | 진입 조건 |
| `_rr_lines` | 18 | R/R |

문장·조건·순서는 그대로 옮겼다. 줄 순서(결론→판정→기술→SMC→수급→횡보→신호→진입→R/R→손익)와 실행 게이트 문구 정렬(`align_precision_narrative_display`)도 같다.

## 검증

- 기존 HTML 고정값 87개 사례(`tests/golden/precision_narrative.json`) 통과.
- 분리 전 함수를 `tests/golden/precision_narrative_pre_split.py`로 고정하고, 원래의 본문 AST 해시 검사는 이 고정본에 적용했다. 새 테스트 `test_split_matches_frozen_pre_split_copy`는 고정 사례와 무작위 3,000건에서 새 함수와 고정본의 출력이 같은지 본다. 일부러 문구 한 곳을 바꾸면 이 테스트가 실패하는 것도 확인했다.
- 별도로 무작위 입력 40,000건(빈 값·NaN·None·게이트 상태·판정 코드 조합)에서 분리 전후 출력이 모두 같았다.
- Python 3.13에서 `ast.dump` 형식이 달라 main에서도 실패하던 `test_legacy_body_and_signature…`는 다른 테스트와 같은 방식(`show_empty=True`)으로 고쳤다. 운영 Python(<3.12)에는 영향 없다.
- 판정·점수·비중·시장방어·R/R·금액·TTL 변경 0.

## 운영 확인과 정정 (12/5 21:4x KST)

이 함수는 운영 화면에서 호출되지 않는다. 11/20 `db3c2ced`가 차트 아래 종합 해설을 A/B/C 시나리오 패널(`build_precision_scenarios`)로 바꾼 뒤 호출하는 곳은 테스트와 app.py 래퍼 정의뿐이다(현재 main 검색으로 확인). 그래서 #245는 운영 영향 0이고 화면으로 확인할 대상이 없다. 동등성 근거는 테스트뿐이다. Reboot는 원격 클릭이 권한 검사에 막혀 하지 않았다(21:42 로드 시 경고 배너·예외 없음, OKTA 정밀관측소 정상). 다음 분리 대상은 화면 호출을 먼저 확인한다: `detailed_evaluation_blocks`(app.py 24781행에서 호출), `render_today_market_memo_panel`(29183행).

## 2단계: 포트폴리오 상세 평가 문장 (같은 PR #246)

- 화면 호출 확인: 자산 현황 '📋 상세 종합 포트폴리오 평가' → '상세 평가 보기' 토글 → `app._render_portfolio_detailed_evaluation`(app.py 25022행에서 호출) → `detailed_evaluation_blocks`.
- `stock_lab_core/portfolio_evaluation_text.detailed_evaluation_blocks` 318→8줄. 공통 입력 `_evaluation_inputs` + 문단 10개(`_period_blocks`·`_risk_blocks`·`_volatility_mdd_blocks`·`_profitability_blocks`·`_concentration_blocks`·`_correlation_blocks`·`_cash_blocks`·`_leverage_blocks`·`_benchmark_blocks`·`_stress_blocks`). 문장·기준값·순서 그대로.
- 검증: 기존 고정 렌더러(11/29 `d612bba6`) 대비 호출 동일 테스트 통과, 무작위 지표 40,000건 분리 전후 출력 동일, 음성대조(문구 1곳 변경 시 실패), `check_refactor --scope all` 2,561/0.

### 2단계 운영 확인

- 운영(12/5 22:29~22:31 KST, Reboot 전): 집 PC 원격 Reboot 클릭이 권한 검사에 두 번 막혀 Reboot 없이 확인. 경고 배너·예외 없음. 📊 포트폴리오 분석 맨 아래(위치 정정: 자산 현황 아님) '분석 실행' 1회 → '상세 평가 보기'에서 블록 11개 모두 표시, 숫자는 위쪽 지표 카드와 일치(위험도 88, 변동성 18.0%, MDD −21.4%, 상위3 80.9%, 대기자금 6.1%, 레버리지 환산 39.2%, 스트레스 −38.4%). 자동 배포는 이미 읽은 모듈을 유지할 수 있어 새 모듈이 실제로 올라갔는지는 미확인 → 사용자 Reboot 뒤 재확인.
- 운영(Reboot 후): 사용자 지시로 12/5 22:41:5x KST Reboot(약 40초 502 뒤 22:43 정상). 경고 배너·예외 없음. 22:43 '분석 실행' → 상세 평가 블록 11개 제목·본문·숫자가 Reboot 전(22:30)과 모두 같음(스트레스 −38.4%·7,604,735원 등). #246 새 모듈 운영 확인 완료. #245도 이 Reboot로 반영(화면 미사용).
- 문구 의심 3건(분리 전부터 있던 문구, 미수정·사용자 결정 대상): 벤치마크 Beta 0.15에도 '방어적(시장의 절반 수준으로 반응)'(Beta<0.6 한 구간), 위험도 본문이 MDD −21.4%(주의 필요)에도 '변동성·MDD는 아직 큰 하락을 겪지 않아 낮게 나오지만'(분석기간<252일이면 항상), 스트레스 본문 '버티면 결국 회복됩니다' 단정.
