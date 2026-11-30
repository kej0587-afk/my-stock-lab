import pytest

from scripts.export_listing_reference import listing_rows, read_themes


def test_local_master_retains_market_identity_and_multiple_themes(tmp_path):
    for venue, suffix in (("kospi", 227), ("kosdaq", 221)):
        name = "우선주" if venue == "kospi" else "코스닥 주식"
        code = "00123A" if venue == "kospi" else "001234"
        isin = "KR7000000001" if venue == "kospi" else "KR7000000002"
        # KIS uses a 40-byte cp949 name and ASCII fixed-width fields.
        tail = "ST1000100020003".ljust(suffix)
        raw = code.ljust(9).encode() + isin.encode() + name.encode("cp949").ljust(40) + tail.encode()
        (tmp_path / f"{venue}.mst").write_bytes(raw + b"\r\n")
    (tmp_path / "theme_code.mst").write_text("010테마 가      001234   \n011테마 나      001234   \n", encoding="cp949")
    for venue in ("NAS", "NYS", "AMS"):
        row = ["US", "00", venue, "", "SAME", "", "", "Company", "2"] + [""] * 15
        (tmp_path / f"{venue.lower()}mst.cod").write_text("\t".join(row) + "\n", encoding="cp949")
    rows = list(listing_rows(tmp_path, "2026-11-30", read_themes(tmp_path)))
    assert len({row[0] for row in rows}) == 5
    assert rows[0][2:5] == ("00123A", "KR7000000001", "우선주")
    assert rows[1][7:11] == ("0001", "0002", "0003", "010 테마 가 | 011 테마 나")
    assert {r[0] for r in rows[2:]} == {"US:NAS:SAME", "US:NYS:SAME", "US:AMS:SAME"}


def test_layout_change_is_reported(tmp_path):
    (tmp_path / "kospi.mst").write_bytes(b"short\n")
    with pytest.raises(ValueError, match="layout"):
        list(listing_rows(tmp_path, "2026-11-30", {}))

