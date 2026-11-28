# 신규진입 1·2·3차 표시행 분리

- 시작 main0658a70f, 저장시각 감사5257ee6b 이후 진행. 원계산/DB시각 감사는 별도 문서20261128_snapshot_timeline.md에 기록.
- render_entry_execution_plan의1·2·3차 dict조립만 기존precision_plan_rows.build_precision_entry_rows로 이동. 함수394→380줄. 가격선정·회차비율·R/R·시장게이트·최종체크·금액산정은 원위치, 계산순서와 문구 유지. 신규 모듈/캐시/외부조회 없음.
- precision_build의 로드/디스크SHA진단에 기존precision_plan_rows를 추가. 표시행helper 불일치를 배포검증에서 확인 가능.
- 이전cf8cf330 원함수와 helper인라인확장 AST완전동일. 고정288조합(국내/미국/레버리지,보유/미보유,실행/방어,코어/신규코어/정찰/잘못된가격/월적립/회차기록,환율0/1400)의 반환계획·표·HTML·안내문·입력불변 비교. 집중383통과/실패0.
- 분리전 decision 선택회귀1,674통과/실패·오류·skip0,170.549초. 최초검사도1,674통과였으나 검사도중별도시각시험파일을추가해source-consistency gate거절. 파일변경없이재실행한위결과를정식기준으로사용. 검사통과를위해골든변경없음.
- 운영변경전 GOOGL·SOXL 완료ZIP/하단진입표·SOXL단기관찰세전략확인. 최초연결에news_evidence import KeyError1회,일반Rerun후정상. 이번행분리전발생이며원인단정/추측수정없음.
- 개인검토파일 cache/entry_rows_20261128 Git제외. 변경 후 decision 1,674통과/실패·오류·skip0,163.445초. 최초 후검사2실패는 편집 시 붙은BOM의 AST 파싱오류였고 원래UTF-8로 복구 후 통과. 골든/테스트정책완화없음. 전체suite/속도개선측정아님. 운영비교는 아래 추가.

## 배포 후 운영 확인

- 구현1e91d6ed를 main에 푸시하고 Cloud에서 직접 Reboot. GOOGL·SOXL 완료 검토 ZIP에서 해당 커밋 및 precision_plan_rows 로드/디스크SHA 일치, restart_required=False 확인.
- 동일22:19 시장 원입력으로 분리 전후 비교: 두 종목 main_decision·entry_plan·execution_readiness·final_check 완전동일. GOOGL7행/SOXL8행의 가격·금액/수량·R/R·보류 사유 포함. 개인ZIP과 비교JSON은cache/entry_rows_20261128에만 저장.
- 운영 신규진입표 및 SOXL A/B/C 탭 직접 전환, 단기관찰 세전략 영역 확장 정상. 단기 자료 조회 버튼은 누르지 않았으며, 이번 검증은 영역 표시/계획 결과 확인이다. 단기 전략 새 백테스트를 실행한 것으로 확대하지 않는다.
- 재부트 이후 import KeyError 미재현. 앞서 재시작 전 한 번 발생해 Rerun으로 복구한 초기 import 오류는 별도 원인 확인 대상으로 기록.

## 다음 한 건

간헐적 초기 import KeyError의 실행 로그·모듈 로드 경로를 확인하고 재현된 오류만 수정. 기존 정책/캐시 유지, 재현 근거 없으면 추측 수정하지 않는다. 이후 남은 상태/안내문 조립 분리 검토. 미확인4건·비교 가능한 두 거래일 오늘한줄·11월30일 선물 재개 후13:00ET 대비 문구는 별도 대기.
