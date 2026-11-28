# 오늘점검 저장 시각 감사

## 과거 운영 근거

| 원계산 | 확인된 생성·조회 기록 | DB 저장시각/버전·계산 세션 |
|---|---|---|
| 21:18 | 전체 계산 21:17:30~21:19:27, calculation=True. 계산 직후 CSV가 새 전체 계산/21:18. 21:21 및21:27 복원 CSV도21:18 유지 | 과거 ZIP에 DB updated_at/revision 없음. 원계산은 종목 계산 완료시점이며 화면 마감시각과 다름 |
| 21:37 | 이전 관측소 작업 후 Today 복원 화면에서 확인 | 당시 계산 버튼/세션 로그 없음. 생성 주체·DB 저장 시각·revision 특정 불가 |
| 22:19 | 이전 작업 22:29 Today 복원 CSV 및 관측소 cold/warm ZIP 모두22:19, 전체계산0 | 읽은 세션의 계산0은 다른 세션의 계산 여부를 증명하지 않음. DB 과거 revision 미보존 |

개인 근거는 cache/today_durable_20261128, cache/precision_plan_text_20261128, cache/market_context_20261128에만 보존. 동일 계좌의 최신 한 행을 교체하는 저장 구조이므로 과거 세 revision의 작성자를 사후 복원할 수 없다. 과거 기록을 추정으로 채우지 않는다.

## 현재 저장 경로

- 오늘점검 버튼 반환값 run_summary=True일 때만 begin_calculation→refresh_today_summary→finalize_summary 저장→save_completed_display 저장이 실행된다.
- finalize_summary는 재표시에도 호출되지만 run_summary=False이면 save 콜백을 호출하지 않는다. 완료 표시의 두 번째 저장도 UI의 동일 조건 안에 있다.
- 원계산 last_run은 종목 계산 종료 후 KST 분 단위로 생성한다. DB updated_at은 UTC 쓰기시각, payload.saved_at은 로컬 직렬화 시각, revision은 DB 쓰기마다 새 UUID다. 화면 검토시각은 별도이며 원계산으로 사용하지 않는다.
- 계산 중 첫 저장은 로컬에 저장될 수 있지만 완료표가 없는 payload는 영구 저장 검증에서 거절된다. 완료표가 이미 있으면 첫 저장도 가능하다. 따라서 DB 쓰기 횟수/버전을 전체 계산 횟수와 동일시하면 안 된다.
- 새 서버 load의 hydrate_snapshot_payload는 임시파일에 기존 payload를 복사할 뿐 DB UPDATE나 새 saved_at 생성이 아니다. 유효기간은 restore_inputs.calculated_at 기준2시간이며 DB updated_at, 파일mtime, 화면검토시각으로 연장하지 않는다.

## 고정 입력 재생 (실제 운영 DB 쓰기 아님)

- tests/test_today_snapshot_timeline.py: 기존104행 fixture+모의DB로 시간21:18→21:37→22:19→23:17→23:19 재현.
- 단순조회: 원계산21:18, payload.saved_at, DB updated_at, revision,104행 모두 유지. 새 세션 전체계산0, DB쓰기는 최초1회뿐. 23:19에는2시간경과로 복원거절, DB변경없음.
- 계산버튼 경로: 실제refresh_today_summary 콜백을 각 세션1회 호출. 원계산21:37/22:19로 변경, DB updated_at과saved_at도 해당시각, 새revision. 원 세션의21:18결과를 다시 표시해도 최신DB를덮어쓰지않음.
- 관련55테스트통과. 초기2실패는 시험시계가 datetime 하위형 대신 원형을 반환해 type검증에 걸린 테스트설정문제였으며 시험시계만수정. 제품 오류/TTL 연장 재현 없음, 운영 저장코드 변경 없음.

## 다음 한 건

신규진입1·2·3차 표시행 조립만분리하고 기존고정입력/운영하단을대조. 미확인4건·두거래일오늘한줄·11월30일13:00ET는별도대기.
