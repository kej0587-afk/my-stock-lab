"""Research input integrity across Git line endings, without relaxing price checks."""
import hashlib
import json
from pathlib import Path
import sys

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import research_individual_stocks as research
import mock_stock_ledgers as ledger


@pytest.mark.parametrize('kind', ['lf', 'crlf', 'changed', 'missing'])
def test_kr_snapshot_line_endings_and_content(tmp_path, monkeypatch, kind):
    code = '108490'
    raw = (research.BASE_DIR / 'kr/naver' / (code + '.csv')).read_bytes().replace(b'\r\n', b'\n')
    folder = tmp_path / 'kr/naver'
    folder.mkdir(parents=True)
    (tmp_path / 'universe.json').write_text(json.dumps({code: {'yahoo': code + '.KQ'}}))
    (tmp_path / 'kr/manifest.json').write_text(json.dumps({'naver': {code: {
        'sha256_csv': hashlib.sha256(raw).hexdigest()}}}))
    if kind != 'missing':
        contents = raw.replace(b'\n', b'\r\n') if kind == 'crlf' else raw
        if kind == 'changed':
            contents = contents.replace(b'304000', b'304001')
            assert contents != raw
        (folder / (code + '.csv')).write_bytes(contents)
    expected = research.load_kr()[0][code] if kind in ('lf', 'crlf') else None
    monkeypatch.setattr(research, 'BASE_DIR', tmp_path)
    frames, _, _, meta = research.load_kr()
    if expected is not None:
        pd.testing.assert_frame_equal(frames[code], expected, check_exact=True)
    else:
        assert not frames and 'error' in meta[code]


@pytest.mark.parametrize('offline', [True, False])
def test_no_valid_snapshot_preserves_existing_ledger(tmp_path, monkeypatch, offline):
    sentinel = tmp_path / 'ledger.csv'
    sentinel.write_bytes(b'previous confirmed records\n')
    monkeypatch.setattr(ledger, 'snapshot', lambda _: ({}, {}, {}, {}, {}))
    with pytest.raises(SystemExit, match='미확인'):
        ledger.run('kr', offline=offline, out=tmp_path)
    assert sentinel.read_bytes() == b'previous confirmed records\n'
    assert list(tmp_path.iterdir()) == [sentinel]
