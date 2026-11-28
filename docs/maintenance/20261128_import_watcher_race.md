# 초기 import KeyError: 소스 감시와 동시 import 경합

## 운영 근거

- 시작 main5ae9f961 / 미커밋 없음. 실제 운영 Manage app 로그에서 UTC14:01:25 GitHub pull,14:01:28 Updated app 직후 `stock_lab_core.sec_rate`, `stock_lab_core.result_cache` KeyError 확인. 두 오류 모두 CPython `_load_unlocked:701`에서 발생. 운영 Python3.11.18, Streamlit1.56.0.
- 앞선 news_evidence 오류도 같은 importlib 완료 위치였으나 그 당시 파일 이벤트 자체의 로그는 미보존. 따라서 과거 모든 사례를 동일 원인으로 확정하지 않는다.
- 앱의 계산 코드가 dict값을 읽다 실패한 것이 아님. CPython은 모듈 실행 종료 후 sys.modules에서 모듈을 다시 꺼내는데, 그 사이 외부 삭제가 발생하면 해당 모듈명을 KeyError로 낸다.
- 설치된 Streamlit1.56.0 LocalSourcesWatcher.on_path_changed는 변경 이벤트에서 감시 대상 모듈을 sys.modules에서 삭제한다. import lock과 별개로 실행되어 다른 세션의 초기 import와 경합할 수 있다. 이번 운영 로그와 일치하는 재현 경로이며, 운영 sys.modules 삭제 순간 자체를 계측한 것은 아니다.

## 고정 재현과 수정

- Python3.11.9/Streamlit1.56.0의 격리 subprocess에서 실제 news_evidence/sec_rate/result_cache 소스를 정상 실행한 직후 import완료 직전에 멈춤. 실제 Streamlit 감시 등록·on_path_changed 콜백을 전달하면 세 모듈 모두 같은 KeyError/_load_unlocked 재현. 임의의 종목자료나 네트워크 오류를 주입하지 않음.
- `fileWatcherType=none`에서는 실제 감시 등록이 생기지 않아 모듈 삭제 이벤트도 없고, 세 모듈 import와 같은 프로세스 재import가 정상. 6조건 재현검사 통과.
- .streamlit/config.toml에 server.fileWatcherType=none 설정. 판정·자료조회·금액·SEC요청한도·캐시TTL 변경 없음. 예외를 삼키거나 실패 import를 무작정 재시도하지 않음.
- precision_build 검토정보에 source_watcher_type을 추가해 CLI/환경변수에 의해 설정이 덮였는지 실제 운영 값으로 확인. 진단 필드만 추가하고 판정이나 restart_required 규칙은 변경하지 않음.
- 집중313통과/실패0(재현7조건·빌드정보·기존288계획조합·SEC제한·성공캐시 포함, 중복 합산 금지). 전체suite 재실행은 하지 않았으며 기존판정 선택회귀1674통과 기록은 이전 작업의 검증으로 구분.

## 배포 규칙

- **푸시 → Cloud Reboot → 실제 로드/디스크SHA와 source_watcher_type=none 확인.** 푸시만으로 새 Python모듈이 적용된다고 가정하지 않는다. 브라우저 새로고침/Rerun은 프로세스 재시작을 대신하지 못함.
- 버튼·탭·위젯에 의한 Streamlit rerun은 그대로 동작한다. 데이터캐시TTL을 늘리거나 끄지 않는다.
- 로컬 개발에서만 필요시 `streamlit run app.py --server.fileWatcherType=auto`로 옵트인. 여러세션+파일변경에 동일 경합이 다시 발생할 수 있어 운영에는 적용하지 않는다.
- 공식 설정: https://docs.streamlit.io/develop/api-reference/configuration/config.toml
- 설치 소스: .venv311/Lib/site-packages/streamlit/watcher/local_sources_watcher.py 및 watcher/path_watcher.py. 공급처 패키지 코드는 수정하지 않았다.

## 운영 검증 완료

- d10c0326 및 4a2046bd main 푸시, 직접 Cloud Reboot 완료. 후자는 검토 ZIP 허용목록에서 새 source_watcher_type 진단 필드가 빠진 문제만 수정. 최초 ZIP의 필드 부재를 운영 설정 None으로 해석하지 않았다.
- 최종 운영 ZIP: base_commit=4a2046bd, source_watcher_type=none, restart_required=False, 기록된 로드/디스크 SHA 일치. 새 세션 초기 기동 및 기존 세션 일반 Rerun 후 완료 결과 정상 표시; 초기 import KeyError 미재발(이번 유한 검증 범위).
- SOXL 변경 전후와 GOOGL 최종 배포 및 일반 Rerun 전후 main_decision, entry_plan, final_check, execution_readiness 모두 동일. 차트 아래 신규진입 표와 단기 패널까지 확인. 전체 종목 재계산이나 단기 백테스트 재실행은 하지 않았다.
- 추가 집중86통과20.30초/실패0. 앞선313통과36.65초와 겹치므로 합산하지 않는다. 기존288계획조합 및 캐시/SEC 계약을 재사용했고, 전체suite와 장시간 동시 세션 부하 시험은 이번 범위 밖이다.
- 개인 원본 ZIP·전후 비교는 cache/import_watcher_20261128에만 보존(Git 제외). 기존 투자 임계값·시장방어·월적립·L3·금액·캐시 유효기간 유지.

## 다음 한 건

render_entry_execution_plan의 남은 상태·안내문 조립을 기존 계약으로 고정하고 작은 단위로 분리 검토. 미확인4건/두거래일오늘한줄/11월30일13:00ET는 별도 대기.
