# 미국 시간외 거래량 공급처 확인

## 실조회와 수정
Yahoo는 프리 구간 OHLC를 주면서 volume=0을 반환했다. 12/2 09:45 ET 정규장 OHLCV와 연결된 응답에서 OKTA/SOXL/GOOGL의 정규장 4봉은 양수, 시간외 48/63/66봉은0. 표시용 시간외0을NaN으로 두어 거래량평균/RVOL의거짓분모를막았다. 원값SourceVolume보존. 공급처추가조회나TTL변경없음.

## 공식 자료 비교
- [Alpaca Market Data FAQ](https://docs.alpaca.markets/us/docs/market-data-faq): IEX는단일거래소이며SIP가통합시장자료. 최근15분SIP권한은별도구독필요. IEX거래량을전체시장거래량에끼워넣지않는다.
- [한국투자 공식 해외분봉조회](https://github.com/koreainvestment/open-trading-api/blob/main/examples_llm/overseas_stock/inquire_time_itemchartprice/inquire_time_itemchartprice.py): NMIN분단위/NREC최대120. 일반NAS/NYS/AMS와주간BAQ/BAY/BAA를구별. 이번검증은일반시장만.
- [한국투자 공식 응답 필드](https://github.com/koreainvestment/open-trading-api/blob/main/examples_llm/overseas_stock/inquire_time_itemchartprice/chk_inquire_time_itemchartprice.py): evol체결량, xymd/xhms현지기준, kymd/khms한국기준. 이문서만으로시간외지원범위·통합시장전체거래량·시작/끝봉시각을확정하지않는다.

## 준비한 확인 방법
사용자는한국투자OpenAPI사용가능이라고답변. 로컬에는키가없다. Cloud키는확인전.
Cloud App settings → Secrets 첫[섹션]위에아래실제발급값을직접설정한다. 비밀값을채팅/Git에올리지않는다.
```toml
KIS_APP_KEY = "실전 앱키"
KIS_APP_SECRET = "실전 시크릿"
```
기존기본URL은실전시세서버. 모의/타서버에는새검증경로로인증정보전송하지않는다.
정밀관측소→이동평균·자동갱신설정→한국투자분봉연결확인에서거래소선택후버튼클릭. 기존OAuth토큰캐시재사용, 분봉1회·최대120, 주문API없음.
심볼이없거나다르면symbol_unverified, 시각/가격모순은행제외. 키/토큰/상세오류본문출력없음. 확인결과는Yahoo봉에자동병합하지않는다.

## 남은 한 건
설정후세종목실응답비교. 정규장양수는시간외지원증거가아니다. 프리/애프터시간대의동일시각검증이필요하다. 다른공급처거래량만YahooOHLC에끼워넣는방식은보류한다.
