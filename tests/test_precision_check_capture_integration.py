"""Capture original precision evidence without changing any decision output."""
import io
import json
import zipfile

import pytest

from tests.test_final_check_extraction import CASES, run_case, digest, GOLDEN
from stock_lab_core.precision_review_export import build_precision_review_export_zip


@pytest.mark.parametrize('case_id,changes,options', CASES, ids=[c[0] for c in CASES])
def test_capture_keeps_original_full_decision(app_module, case_id, changes, options):
    evidence = {}
    actual = run_case(app_module, changes, options, review_sink=evidence)
    expected = json.loads(GOLDEN.read_text(encoding='utf-8'))['cases'][case_id]
    assert digest(actual) == expected
    assert evidence
    data = build_precision_review_export_zip(
        selected_ticker='TEST', result_ticker='TEST',
        final_check={'rows':actual[0], 'summary':actual[1]},
        final_check_evidence=evidence)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        saved = json.loads(archive.read('snapshot.json'))['sections']
        assert saved['final_check_evidence']
        assert saved['final_check']['summary']['final_label'] == actual[1]['final_label']
        assert 'final_check_evidence.csv' in archive.namelist()


def test_valuation_capture_reuses_original_queries(app_module, monkeypatch):
    import stock_lab_core.valuation_inputs as vi
    calls = []
    monkeypatch.setattr(app_module, 'fetch_valuation_snapshot', lambda _: calls.append('valuation') or None)
    monkeypatch.setattr(app_module, 'get_analyst_snapshot', lambda _: calls.append('analyst') or {})
    monkeypatch.setattr(vi, 'resolve_valuation_inputs', lambda *a: ({'forwardPE': 10}, {'애널목표상태':'no_target'}))
    monkeypatch.setattr(app_module, 'ensure_fin_meta_for_valuation', lambda *a: {})
    monkeypatch.setattr(app_module, 'build_valuation_fields_from_fin_meta', lambda *a: {'annualRevenue': 100})
    monkeypatch.setattr(app_module, 'build_valuation_interpretation', lambda *a, **k: dict(headline='중립',note='fixed',target_upside=2))
    baseline = app_module.get_valuation_headline_for_final_check('TEST', False, 100)
    assert calls == ['valuation', 'analyst']
    calls.clear()
    evidence = {}
    captured = app_module.get_valuation_headline_for_final_check('TEST', False, 100, _review_sink=evidence)
    assert captured == baseline and calls == ['valuation','analyst']
    assert evidence['current_price'] == 100 and evidence['data']['forwardPE'] == 10
    assert evidence['data']['annualRevenue'] == 100 and evidence['source'] is None
