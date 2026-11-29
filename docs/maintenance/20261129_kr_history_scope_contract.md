# 국내 이력 요청 재사용 회귀검사 정합성

## 원인

시작 main41b687be/미커밋 없음/원격main 일치. prices 선택검증에서667건 중666통과·1실패를 재현했다(pytest64.71초/게이트66.409초). 실패는 `test_all_app_functions_except_scope_wrapper_unchanged`의 현재 render_today_queue_tab 전체 AST와 과거661431f9 전체 AST 동등성 비교다.

두 함수의 실제 차이는1282456a에서 진단용 빌드정보를 `get_report_build_info`에서 `today_build_info`로 바꾼 두 호출과 import 한 줄이다. 국내 이력 재사용 context, 내부 계산 호출, 점수/가격/금액 산식의 변화가 아니었다. 따라서 이 실패 자체는 현재 동작 오류의 증거가 아니다.

## 변경

- 24244c3e→661431f9 과거 추출에서 wrapper 외 앱 전체가 그대로였다는 불변 검증은 유지하고 이름을 역사 검증으로 명확히 했다. 참조커밋/고정응답/golden은 바꾸지 않았다.
- 현재 앱에는 실제 render_today_queue_tab을 호출하는 계약검증4건(정상/예외 × 재사용모듈 존재/구버전부재)을 추가했다. UI와 무관한 조회만 대역으로 바꾸고 실제 국내 이력 Reader/요청scope/성능trace를 실행한다.
- 한 실행에서 같은 요청2회→외부대역1회, 실행간 미재사용/원자료·attrs 동일/예외전파/두 context 정리/구버전 경고와 기존2회조회/진단빌드 연결을 검증한다. 앱 import 후 본체의 무거운 전체종목 계산 대신 고정 입력 renderer를 사용하므로 운영 전체계산 검증으로 해석하지 않는다.
- 앱·stock_lab_core·설정·판정·시장방어·월적립·L3·TTL는 수정하지 않았다. 테스트만 변경했다.

## 검증

- 해당 파일12통과/실패0(20.22초).
- 음성대조: 메모리상의 wrapper AST에서 history_scope만 제거한 변형은 새 계약검사에서 실패했다. 실제 소스파일이나 golden 수정 없이 검사 감지력을 확인했다(cache/kr_scope_negative_control.log).
- prices 최종671통과·실패0·오류0·skip0(64.861초), 실행중 소스변경0. 증거 cache/refactor_checks/prices_hlnx8j_b/summary.json. 전체suite·운영UI·실제성능 검증 아님. 앱 변경이 없어 재배포 검증용 Reboot는 필요하지 않다.

## 다음 한 건

전체 테스트를 한 번 실행해 선택검증 밖의 현재 실패와 과거 기록을 구분하고, 실제 운영판정 회귀를 우선 분류한다. 공급처 일봉1건·미확인4건·비교 가능한 두 거래일·11월30일13:00ET 대기는 유지한다.
