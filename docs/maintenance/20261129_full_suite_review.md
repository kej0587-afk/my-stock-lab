# 2026-11-29 전체 회귀검사 정리

## 범위와 환경

- 시작 커밋 `662340284ce67dabcbb8295ed5b9f0bae37b19d3`, 작업트리 깨끗함/원격 main 일치.
- Python 3.11.9, pytest 9.1.1, pandas 2.3.3, Streamlit 1.56.0, yfinance 0.2.66.
- 앱/core/운영 의존성/투자 점수·판정·금액·시장방어·월적립·L3·캐시 유효기간 변경 없음.
- 이전 prices 선택검증 671통과는 전체 검증 결과로 사용하지 않았다.

## 발견 및 최소 수정

| 분류 | 재현 결과 | 수정 |
|---|---|---|
| 테스트 수집 오류 | 루트 기본 pytest가 Git 제외 cache의 옛 실험 스크립트를 수집. 해당 스크립트가 import 중 중첩 pytest/SystemExit를 실행하여 3.95초 만에 중단, 정식 테스트 미실행 | `pytest.ini`의 `testpaths = tests`로 정식 회귀검사 범위 명시. 개인 cache 파일은 보존 |
| 오래된 테스트 실행 환경 | `test_today_queue_display_refactor.py` 64건이 `measure` NameError. 실제 app.py에는 정상 import가 있지만 AST로 잘라 실행하는 테스트 환경에는 없음 | 앱과 동일한 실제 계측 helper import. 판정/표시 기대값·기준커밋 그대로 유지 |
| 오래된 테스트 실행 환경 | `test_today_queue_flow_scope.py` 3건이 `snapshot_io` NameError. 실제 앱은 분기 이전에 TodaySnapshotIO를 생성하지만 테스트는 계산 분기만 실행 | 테스트에 저장 시작 callback 주입. 계산 전 정확히 한 번 호출됨도 확인. 실제 DB 접근 없음 |
| 선택 검증 도구 부재 | 마크다운 표 분리 검사 1건이 `markdown_it` 미설치로 skip | 로컬 테스트 환경에 markdown-it-py 4.3.0/mdurl 0.1.2 설치 후 재검증. 운영 requirements 변경 없음 |

기본 수집/명시적 `tests` 수집 모두 11,812건이며 테스트 함수별 매개변수 사례 수도 동일하다.
gzip 바이트를 직접 표시한 매개변수 ID 1건은 생성 시각 바이트가 달랐지만 함수/사례 수는 동일하다.
테스트 삭제·xfail/skip 추가·golden 재생성·기대 판정 완화는 하지 않았다.

## 검증

| 실행 | 결과 | 경과시간 |
|---|---|---|
| 수정 전 정식 전체 `pytest tests -q` | 11,744통과 / 67실패 / 1skip / 86warnings / 18subtests 통과 | 862.96초 |
| 두 실패 파일 보완 후 | 70통과 / 실패0 | 14.82초 |
| 수정 후 기본 전체 `pytest -q` | **11,812통과 / 실패0 / 오류0 / skip0 / 86warnings / 18subtests 통과** | 845.66초 |

JUnit에서도 실패/오류/skip 0을 확인했다. 남은 회귀 실패는 이번 환경 기준 0건이다.
86개 경고는 pytest/라이브러리 폐기 예정 기능, pandas 자료형/날짜 추론 등으로 별도 유지했다.
전후 경과시간은 테스트 실행시간이며 앱 성능 개선 수치가 아니다.
app.py·stock_lab_core·requirements·golden 변경 없음, `git diff --check` 통과.

재현 명령(저장소 설치 환경):

```powershell
.venv311/Scripts/python.exe -m pip install markdown-it-py==4.3.0
.venv311/Scripts/python.exe -X utf8 -m pytest -q
```

로컬 로그/JUnit: `cache/full_suite_20261129_*` (Git 제외).
자동검사 결과는 운영 화면·외부 공급처 정확성·앱 실제 속도 검증을 대신하지 않는다.
운영 코드 변경이 없으므로 이번에는 운영 계산/Reboot를 수행하지 않는다.

## 다음 한 건

미확인 최종체크 4건의 원입력 재확보 여부를 확인한다. 마지막 기록은 주문·자금 근거 부족 3건과
가격 기준일 1건이며, 근거가 없으면 미확인을 유지하고 시장방어만 해제 가능한 후보로 승격하지 않는다.
별도 대기: 공급처 일봉 미복구 1건, 두 비교 거래일의 오늘 한 줄, 11월 30일 선물 재개 후
이전 단축장 `13:00 ET 대비` 운영 확인. 이번 전체 테스트 통과만으로 이 대기들을 완료 처리하지 않는다.
