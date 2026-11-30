# 오늘점검 가격조건 참고검증

2026-11-30 운영 내보내기의 01 오늘점검과 98 원판정 감사표를 (티커, 판정코드)로 대조했다. 두 표 모두 103행·26종 코드이며 모두 현행 행동군 사전에 등록돼 있었다. 그중 33행이 자동 연결됐다(구조훼손 12, 우량주 회복 19, 신규대장 2). 70행은 지원 조건이 없어 선택을 비운다. 85열 간편 다운로드에는 원판정코드가 없어 이 집계에는 원판정 감사표를 썼다. 출력 당시의 시장·계좌 원계산은 그 기록의 시각을 따른다.

## 여섯 가격조건과 판정코드

아래 목록은 `infer_signal_backtest_types_from_decision`에서 자동 선택되는 24개 코드 전부다. 현행 행동군 표의 128개 코드와 추가 등록 4개를 조회했다. 현재 판정명·분기와 코드는 원판정표에서 읽고, 수동 연구 선택은 자동 연결과 구분한다. 원판정별 정책과 분기 순서는 [현행 정책 가이드](20261124_decision_policy_proposal.md)에 있다.

| 과거 가격조건 | 자동 연결 코드 | 참조하는 과거 일봉 조건 |
|---|---|---|
| 신규대장 후보 | NEW_ENTRY_LEADER, LEADER_MA5_FAST_PULLBACK_ENTRY, LEADER_MA5_PULLBACK_ENTRY, HOLDING_LEADER_ADD_REVIEW | MA20 > MA50 > MA120, 20일 수익률이 기준지수보다 3%p 초과, MACD가 신호선 위에서 상승, MFI <85·RSI <70·%B <1.05, 고점 대비 >−15%·당일 >−4%·종가 ≥ MA20×0.98 |
| S급 눌림목 | S_PULLBACK_ENTRY, S_PULLBACK_ADD_ON, HOLDING_S_PULLBACK_ADD_REVIEW | 같은 정배열과 상대수익률 조건, RSI 45~58·%B 0.45~0.80 |
| 우량주 회복 후보 | QUALITY_RECOVERY_CANDIDATE, QUALITY_RECOVERY_SCOUT, QUALITY_RECOVERY_WATCH, HOLDING_QUALITY_RECOVERY_CANDIDATE, HOLDING_QUALITY_RECOVERY_SCOUT | 고점 대비 −45~−8%, 종가 ≥ MA20 및 MA50×0.98, MA20 ≥ 10봉 전 MA20, RSI 40~68·MFI <85·MACD 전일 대비 상승. 기업품질 입력은 사용하지 않음 |
| 52주 신고가 돌파 | BREAKOUT_52W_ENTRY | 종가 > 전일까지의 최고 고가, 당일 등락 >0, MFI <80, %B <0.95 |
| 레버리지 DCA 조건부 | LEVERAGED_DCA_CONDITIONAL, LEVERAGED_RECOVERY_DCA_CONDITIONAL | 레버리지·인버스 상품 확인 후 연결. 고점 대비 −65~−18%, RSI 35~65·MFI <75·%B 0.15~0.80, 종가 ≥ MA20×0.95 또는 MACD 상승. 당시 L3 회차·예산은 미재현 |
| 구조훼손 경고 | STRUCTURE_DAMAGE_NO_ENTRY, STRUCTURE_DAMAGE_HOLDING_CHECK, PRICE_DRAWDOWN_NO_ENTRY, PRICE_DRAWDOWN_HOLDING_CHECK, SINGLE_DAY_BREAKDOWN_NO_ENTRY, SINGLE_DAY_BREAKDOWN_HOLDING_CHECK, DRAWDOWN_20_NO_ENTRY, DRAWDOWN_20_HOLDING_STOP_CHECK, DRAWDOWN_20_HOLDING_CAUSE_CHECK | 고점 대비 ≤−15%, 종가 < MA50, 당일 ≤−6%이며 거래량이 직전 20봉 양의 거래량 평균의 1.2배 이상, 종가 < MA20×0.98 중 하나 |

고점은 최대 252봉(최소 60봉)의 고가다. 신고가 조건만 전날까지로 이동한다. RSI 등 범위 양 끝은 포함한다. MACD는 전일과 비교한다. 사건연구는 다음 봉 시가로 진입하고 진입일을 1일로 세어 5·20·60번째 거래일 종가로 평가한다. 최대낙폭은 진입가 대비 보유기간 중 최저가다. 손절·익절 체결, 수수료·세금·슬리피지, 당시 시장방어·뉴스·재무·계좌·주문금액은 재현하지 않는다. 시가가 없거나 평가일이 도래하지 않으면 해당 성과는 결측이다. 20일 양의 수익률 비율은 유효한 20일 표본에서 수익률이 0을 초과한 비율이다. 별도 모의 장부의 성과는 이 표에 합산하지 않는다.

기존 UI의 미지원 코드 자동 선택 차단은 그대로다. 내부 함수로 알려지지 않은 조건명이 넘어오는 경로 하나가 임의 조건을 실행해 미지원 반환으로 바꿨다. 여섯 지원 분기의 조건식·중복 처리·성과 산식은 수정 전후 AST로 대조했다. [이전 코드 매핑·운영 감사](20261129_signal_validation_mapping.md)

