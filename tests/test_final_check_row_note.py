from stock_lab_core.precision_final_check_view import row_status_note


def test_note_explains_duplicate_rows():
    summary = {"pass_count": 2, "caution_count": 3, "block_count": 1}
    rows = [{"상태": "통과"}, {"상태": "통과"}, {"상태": "주의"}, {"상태": "주의"}, {"상태": "주의"},
            {"상태": "주의"}, {"상태": "차단"}]
    note = row_status_note(summary, rows)
    assert "주의 표 4행 · 독립 근거 3개" in note
    assert "통과" not in note.split(":", 1)[1].split("(")[0]


def test_no_note_when_counts_match():
    assert row_status_note({"pass_count": 1, "caution_count": 0, "block_count": 0}, [{"상태": "통과"}]) == ""
    assert row_status_note({"caution_count": 1}, None) == ""
