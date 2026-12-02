# 미국 시간외 거래량 공급처 확인

## 실조회와 수정
Yahoo는 프리 구간 OHLC를 주면서 volume=0을 반환했다. 12/2 09:45 ET 정규장 OHLCV와 연결된 응답에서 OKTA/SOXL/GOOGL의 정규장 4봉은 양수, 시간외 48/63/66봉은0. 표시용 시간외0을NaN으로 두어 거래량평균/RVOL의거짓분모를막았다. 원값SourceVolume보존. 공급처추가조회나TTL변경없음.

## 공식 자료 비교
- [Alpaca Market Data FAQ](https://docs.alpaca.markets/us/docs/market-data-faq): IEX는단일거래소이며SIP가통합시장자료. 최근15분SIP권한은별도구독필요. IEX거래량을전체시장거래량에끼워넣지않는다.
- [한국투자 공식 해외분봉조회](https://github.com/koreainvestment/open-trading-api/blob/main/examples_llm/overseas_stock/inquire_time_itemchartprice/inquire_time_itemchartprice.py): NMIN분단위/NREC최대120. 일반NAS/NYS/AMS와주간BAQ/BAY/BAA를구별. 이번검증은일반시장만.
- [한국투자 공식 응답 필드](https://github.com/koreainvestment/open-trading-api/blob/main/examples_llm/overseas_stock/inquire_time_itemchartprice/chk_inquire_time_itemchartprice.py): evol체결량, xymd/xhms현지기준, kymd/khms한국기준. 이문서만으로시간외지원범위·통합시장전체거래량·시작/끝봉시각을확정하지않는다.

## 준비한 확인 방법
사용자는 한국투자 OpenAPI 사용 가능 및 Cloud 설정 완료라고 답변했다. 로컬에는 키가 없다. 12/3 운영에서 세 종목 인증·분봉 수신을 확인했다.
Cloud App settings → Secrets 첫[섹션]위에아래실제발급값을직접설정한다. 비밀값을채팅/Git에올리지않는다.
```toml
KIS_APP_KEY = "실전 앱키"
KIS_APP_SECRET = "실전 시크릿"
```
기존기본URL은실전시세서버. 모의/타서버에는새검증경로로인증정보전송하지않는다.
정밀관측소→이동평균·자동갱신설정→한국투자분봉연결확인에서거래소선택후버튼클릭. 기존OAuth토큰캐시재사용, 분봉1회·최대120, 주문API없음.
심볼이없거나다르면symbol_unverified, 시각/가격모순은행제외. 키/토큰/상세오류본문출력없음. 확인결과는Yahoo봉에자동병합하지않는다.

## 12/3 운영 실응답 검증

Cloud Reboot 후 정밀관측소에서 수동 조회하고 JSON을 내려받았다. 원자료와 비교 CSV는 Git 제외 `cache/20261203_kis_audit/`에 보관한다. 인증정보·계좌자료는 포함하지 않는다.

| 종목 | 조회시각 KST | 수신/거절 | 전일 애프터 양수 봉 | 당일 프리 양수 봉 | 최신 봉 ET |
| --- | --- | --- | --- | --- | --- |
| GOOGL / NAS | 12/3 00:07:09 | 120 / 0 | 37 | 66 | 12/2 10:05 |
| OKTA / NAS | 12/3 00:08:07 | 120 / 0 | 36 | 64 | 12/2 10:05 |
| SOXL / AMS | 12/3 00:09:09 | 120 / 0 | 37 | 66 | 12/2 10:05 |

시각은 응답 현지 xymd/xhms와 KST kymd/khms가 일치했다. 최신 봉은 진행 중이며 봉 시작 이후 경과 2.17/3.14/4.16분은 체결 지연 시간이 아니다. 과거 시간외 OHLCV 수신을 확인했지만, 프리·애프터 진행 중 자동갱신은 아직 운영 검증하지 않았다.

Yahoo는 뒤이어 5일/5분/시간외 포함으로 조회했다. 공통 타임스탬프 중 KIS 요청시각에 이미 5분이 경과한 봉만 비교했다. 동일 순간 틱 비교가 아닌, 같은 완료 구간의 공급처 비교다.

| 종목 | 완료 정규장 공통 봉 | KIS 거래량 합계 | Yahoo 거래량 합계 | 정규장 종가 최대 차이 |
| --- | --- | --- | --- | --- |
| GOOGL | 16 | 5,999,231 | 8,868,826 | $0.01501 |
| OKTA | 19 | 2,515,779 | 3,943,734 | $0.04001 |
| SOXL | 16 | 37,186,058 | 109,890,482 | $0.025 |

5분 앞/뒤 이동보다 같은 시각에서 종가 평균 절대 차이가 가장 작았다. 같은 봉 시작시각이라는 관측을 지지하나 거래량 집계 범위까지 증명하지 않는다. 공통 시간외 봉의 Yahoo 거래량은 미확인(원응답 0)이었으며, KIS는 양수였다. 시간외 종가 최대 차이는 GOOGL $0.76, OKTA $1.9302, SOXL $0.41로 공급처를 섞을 근거가 부족하다. KIS를 통합시장 전체 체결량이라고 단정하지 않는다.

중첩 컨테이너의 session_state 접근 오류를 운영에서 발견해 수정했다. 실제 컨테이너 AppTest까지 포함 관련 47통과/0실패. 세 종목 화면·JSON 수신과 오류 해소를 운영 확인했다. 기존 투자판정·금액·일봉·캐시 TTL은 변경하지 않았다.

## 남은 한 건

KIS OHLCV 전체를 함께 사용하는 별도 표시용 5분봉 공급처 선택을 연결한다. 가격은 Yahoo, 거래량은 KIS인 혼합 봉은 만들지 않는다. KIS 제공 거래량·집계 범위 미확인·조회 및 봉 시각을 표시하고 실패 시 마지막 자료와 실패 상태를 유지한다. 실제 프리/애프터 자동갱신은 해당 시간대 확인한다. 현재 KIS는 수동 진단이며 자동 차트 연결 완료로 기록하지 않는다.
