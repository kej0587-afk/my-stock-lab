"""Offline partial final-check replay from a private Today review ZIP."""
import argparse
import io
import json
from pathlib import Path
import sys
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pandas as pd
from stock_lab_core.final_check_review import FILE, replay_final_check_review


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    parser.add_argument('--output', required=True, type=Path, help='Private local CSV output (do not commit)')
    args = parser.parse_args()
    with zipfile.ZipFile(args.archive) as archive:
        if FILE not in archive.namelist():
            parser.exit(2, '미확인: 과거 ZIP에 재검증 원입력이 없습니다. 현재 자료로 대체하지 않습니다.\n')
        if archive.getinfo(FILE).file_size > 25_000_000:
            parser.exit(2, '재검증 파일 크기 한도 초과\n')
        frame = pd.read_csv(io.BytesIO(archive.read(FILE)), dtype=str, keep_default_na=False)
    rows = []
    for _, row in frame.iterrows():
        result = replay_final_check_review(row.get('재검증입력', ''))
        financial = result['financial_check']
        rr = result['rr_check']
        rows.append({'사례ID': row.get('사례ID', ''), '티커': row.get('티커', ''),
                     '재검증': result['status'], '실행가능': '미확인', '한계': result['reason'],
                     '공통체크': json.dumps(result['checks'], ensure_ascii=False),
                     '재무상품재검증': financial['status'],
                     '재무상품체크': json.dumps(financial['row'], ensure_ascii=False),
                     '재무기준근거': json.dumps(financial['basis'], ensure_ascii=False),
                     '재무기준누락': ', '.join(financial['basis_missing']), '재무검증범위': financial['reason'],
                     'RR재검증': rr['status'], 'RR체크': json.dumps(rr['row'], ensure_ascii=False),
                     'RR원입력': json.dumps(rr['basis'], ensure_ascii=False),
                     'RR재산출': rr['recomputed_ratio'], 'RR비율출처': rr['ratio_source'], 'RR검증범위': rr['reason'],
                     '추가체크': json.dumps(result['extended_check'], ensure_ascii=False)})
    pd.DataFrame(rows).to_csv(args.output, index=False, encoding='utf-8-sig')
    print(f'{len(rows)}건 검토 완료 · 실제 매수 허가/저장 결과 변경 없음')


if __name__ == '__main__':
    main()
