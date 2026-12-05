# 2026-12-05 매매일지 (매수·매도 기록 · 타점 점검)

## 배경
- 사용자(12/5 16:58 KST): 매매기록을 보니 기준대로 하지 않고 초단타로 사고팔기를 반복했다. 정확하고 쉽게 기록·관리하고, 타점이 나올 때만 사겠다.
- 기존 월적립 매수 장부(`monthly_fill_view`·`monthly_fills`)는 매수만 받는다. 매도·보유기간·실현손익·매수 당시 판정을 남길 곳이 없었다. 기존 장부는 그대로 둔다.

## 사용자 결정 (12/5 17:00 KST, 카드)
- 타점 = 앱의 기존 매수 판정만: 오늘 월적립 '오늘 추가 가능액'이 0원보다 크면 타점. 이 금액에는 오늘점검 게이트·시장방어·계획 한도가 이미 들어 있으며 다시 계산하지 않는다.
- SOXL 급락반등(−20%) 신호는 연구 기록 그대로이며 실전 타점이 아니다. SOXL·SOXS 단타는 '타점 외'로 기록된다.

## 구현
- `stock_lab_core/trade_journal.py` (순수 함수): 입력 검증, 추가 전용 취소, 먼저 산 것부터 매칭(FIFO, 계좌·종목별), 보유일수(달력일, 같은 날 0일), 수수료 차감 손익, 원화 손익(환율 또는 거래내역 원화금액이 양쪽 모두 있을 때만), 초단타 = 보유 3일 미만, 월간 점검(타점/타점 외/미확인 매수 건수, 초단타 왕복, 판정별 실현손익).
- 타점 외·미확인 매수도 막지 않는다. 이유 한 줄이 있어야 저장된다. 지난 날짜나 월적립 계산에 없는 종목은 그날 판정이 저장돼 있지 않으므로 '미확인'.
- 수수료·환율을 비우면 그 손익은 미확인으로 두고 합계에서 빠진 건수를 표시한다. 기준환율로 채운 거래는 '기준환율 포함'으로 표시한다.
- `trade_journal_store.py`: Supabase `trade_journal` 표, 추가 전용(select/insert RLS만). SQL은 `db_schema.get_trade_journal_create_sql()`이며 표가 없으면 화면에 SQL을 보여 준다.
- `trade_journal_view.py`: 월 적립 리밸런싱 계산기 아래 '📒 매매일지' 접힘 영역. 월적립 장부가 표시되는 조건(로그인·계좌 선택·월적립 저장 표 정상)에서만 보인다.
- 판정·점수·비중·게이트·금액·월적립 장부 변경 0.

## 지난 거래 가져오기 (12/5 추가)
- 증권사 화면에는 단가가 없는 줄이 많아 FIFO 매칭용 거래로 넣지 않는다. `prepare_history`로 '가져온 기록'(event=history)을 따로 저장하고 월별 거래일·매수/매도 줄·실현손익만 보여 준다. 매수 당시 판정은 미확인.
- CSV 열: date, broker, name, buy_qty, sell_qty, price_krw, realized_krw, note. 같은 줄 재업로드는 키로 중복을 막는다(줄 순번 포함). 취소는 일반 기록과 같은 추가 전용 방식.
- 사용자 계좌별 가져오기 파일: `/mnt/project-files/trade_journal/import/` (일반·ISA·연금저축·IRP).

## 테스트
- `tests/test_trade_journal.py` 11건, `tests/test_trade_journal_view.py` 4건(표 없음 → SQL, 타점 외 매수 이유 필수 → 매도 후 초단타 표시, 타점 매수는 이유 없이 저장).
- `check_refactor --scope decision` 1,694건 통과·실패 0 (Cloud Python 3.13, ta 0.11.0 소스 복사).

## 운영 확인 (12/5 KST)
- 17:5x Supabase SQL 실행: "Success. No rows returned". relrowsecurity true, 정책 select·insert, 제약 trade_journal_event_check(trade/cancel/history)·unique(owner_email, trade_key).
- 19:29 Reboot(share.streamlit.io, 집 PC 내장 브라우저, GitHub 로그인). '배포 코드가 바뀌었지만 … 이전 모듈' 경고 사라짐. 자산 현황 → 월 적립 리밸런싱 계산기 → '📒 매매일지' 오류·경고 없이 열림.
- 19:33~19:40 '지난 거래 가져오기': IRP·연금저축·ISA·일반 순서로 각각 '오류 0'일 때 한 번씩 저장. 월별 표 실현손익 합계 = 원본 CSV 합계(숫자는 Git 밖).
- 브라우저 스크립트로 파일 칸에 CSV를 넣었다(내장 브라우저는 파일 선택 창을 못 씀).

## 남은 일
- 입력 폼으로 실제 매수·매도 1건 저장·취소 운영 확인(사용자 실제 거래로).
- 캡처에서 빠진 지난 거래(사용자 정정분) 보충.
- 카카오페이증권 일반계좌 2026년 캡처 분석: `/mnt/project-files/trade_journal/` (전사 CSV·요약). 캡처 합계와 앱 표시 실현손익이 다르다(아래 HANDOFF 참고).
- 거래내역 일괄 입력(파일 불러오기)은 증권사 파일 형식을 확인한 뒤.
