"""Create a private, offline listing reference from the official KIS master files."""
import argparse
import csv
from collections import defaultdict
from datetime import date
from pathlib import Path


def read_themes(directory):
    memberships = defaultdict(set)
    for line in (directory / "theme_code.mst").read_text(encoding="cp949").splitlines():
        theme, name, code = line[:3], line[3:-9].strip(), line[-9:].strip()
        if len(code) != 6 or not name or not theme.strip():
            raise ValueError("Invalid KIS theme record")
        memberships[code].add((theme, name))
    if not memberships:
        raise ValueError("KIS theme master is empty")
    return memberships


def listing_rows(directory, observed, memberships):
    venues = (("kospi", "KOSPI", 227, 288), ("kosdaq", "KOSDAQ", 221, 282))
    for filename, venue, tail_length, record_width in venues:
        for raw in (directory / f"{filename}.mst").read_bytes().splitlines():
            if len(raw) != record_width:
                raise ValueError(f"Unsupported {venue} master layout")
            line = raw.decode("cp949")
            native, isin = line[:9].strip(), line[9:21].strip()
            name, details = line[21:-tail_length].strip(), line[-tail_length:]
            if not native or len(isin) != 12 or not name:
                raise ValueError(f"Invalid {venue} identity")
            groups = sorted(memberships.get(native, ()))
            yield (f"KR:{isin}", venue, native, isin, name, "", details[:2],
                   details[3:7], details[7:11], details[11:15],
                   " | ".join(f"{key} {label}" for key, label in groups), f"{filename}.mst", observed)
    for exchange in ("NAS", "NYS", "AMS"):
        filename = f"{exchange.lower()}mst.cod"
        with (directory / filename).open(encoding="cp949", newline="") as source:
            for row in csv.reader(source, delimiter="\t", quoting=csv.QUOTE_NONE):
                if len(row) != 24 or row[0] != "US" or row[2] != exchange or not row[4]:
                    raise ValueError(f"Unsupported {exchange} master layout")
                yield (f"US:{exchange}:{row[4]}", exchange, row[4], "", row[6], row[7],
                       row[8], "", "", "", "", filename, observed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Directory containing the six extracted KIS masters")
    parser.add_argument("output", type=Path, help="New private CSV file")
    parser.add_argument("--observed", required=True, type=date.fromisoformat, help="Master observation date")
    args = parser.parse_args()
    rows = list(listing_rows(args.source, args.observed, read_themes(args.source)))
    if {row[1] for row in rows} != {"KOSPI", "KOSDAQ", "NAS", "NYS", "AMS"}:
        raise ValueError("At least one listing market is empty")
    if len(rows) != len({row[0] for row in rows}):
        raise ValueError("Duplicate listing identity in supplied files")
    with args.output.open("x", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["상장ID", "시장", "공급처 종목코드", "ISIN", "한글명", "영문명",
                         "공급처 상품그룹", "지수업종대분류", "지수업종중분류", "지수업종소분류",
                         "KIS 분류 테마", "출처 파일", "관측일"])
        writer.writerows(rows)
    print(f"{len(rows)} listing records")


if __name__ == "__main__":
    main()

