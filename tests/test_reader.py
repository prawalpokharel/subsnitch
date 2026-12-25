import datetime as dt

import pytest

from subsnitch import demo
from subsnitch.reader import (ReadOptions, SubsnitchError, detect_date_format, load_many, load_statement,
                              parse_amount, parse_date)


@pytest.mark.parametrize("text,want", [
    ("12.34", 12.34), ("$1,234.56", 1234.56), ("-$5.00", -5.0), ("(12.34)", -12.34), ("12,34", 12.34),
    ("1.234,56", 1234.56), ("-1.234,56", -1234.56), ("5.00 CR", -5.0), ("12.34-", -12.34), ("−9.99", -9.99),
    ("USD 7.00", 7.0), ("1,234", 1234.0), ("", None), ("NETFLIX", None), ("01/02/2026", None),
])
def test_parse_amount(text, want):
    assert parse_amount(text) == want


@pytest.mark.parametrize("text", [
    "03/14/2026", "03/14/26", "2026-03-14", "2026/03/14", "14.03.2026", "14 Mar 2026", "Mar 14, 2026",
    "14-Mar-2026", "20260314", "2026-03-14T08:30:00", "03/14/2026 08:30",
])
def test_parse_date_formats(text):
    fmt, share = detect_date_format([text])
    assert share == 1.0
    assert parse_date(text, fmt) == dt.date(2026, 3, 14)


def test_ambiguous_dates_follow_the_rest_of_the_column():
    fmt, _ = detect_date_format(["01/02/2026", "13/02/2026", "25/02/2026"])
    assert parse_date("01/02/2026", fmt) == dt.date(2026, 2, 1)
    fmt, _ = detect_date_format(["01/02/2026", "03/04/2026"])
    assert parse_date("01/02/2026", fmt) == dt.date(2026, 1, 2)
    fmt, _ = detect_date_format(["01/02/2026", "03/04/2026"], dayfirst=True)
    assert parse_date("01/02/2026", fmt, True) == dt.date(2026, 2, 1)


@pytest.fixture(scope="module")
def rows():
    return demo.generate(seed=3)[0]


@pytest.mark.parametrize("style", demo.STYLES)
def test_every_layout_reads_back_the_same_transactions(tmp_path, rows, style):
    path = tmp_path / f"{style}.csv"
    path.write_bytes(demo.render_csv(rows, style))
    txns, info = load_statement(str(path))
    assert len(txns) == len(rows)
    got = sorted((t.date, round(t.amount, 2)) for t in txns)
    want = sorted((d, round(a, 2)) for d, _, a in rows)
    assert got == want
    assert any("NETFLIX" in t.desc.upper() for t in txns)


@pytest.mark.parametrize("style,label", [
    ("chase", "Chase card"), ("amex", "American Express"), ("apple", "Apple Card"),
    ("capitalone", "Capital One card"), ("citi", "Citi card"), ("bofa", "Bank of America checking"),
])
def test_presets_are_recognised(tmp_path, rows, style, label):
    path = tmp_path / "s.csv"
    path.write_bytes(demo.render_csv(rows, style))
    assert load_statement(str(path))[1].layout == label


def test_column_overrides_by_name_and_number(tmp_path):
    path = tmp_path / "odd.csv"
    path.write_text("When,What,Notes,How much\n2026-01-05,GYM,x,-10.00\n2026-02-05,GYM,x,-10.00\n2026-02-09,PAYROLL,x,900\n")
    txns, _ = load_statement(str(path), ReadOptions(date_col="when", desc_col="2", amount_col="How much"))
    assert [(t.desc, t.amount) for t in txns] == [("GYM", 10.0), ("GYM", 10.0), ("PAYROLL", -900.0)]
    with pytest.raises(SubsnitchError) as err:
        load_statement(str(path), ReadOptions(date_col="Nope"))
    assert "columns in that file" in str(err.value)


def test_type_column_gives_the_sign(tmp_path):
    path = tmp_path / "t.csv"
    path.write_text("Date,Description,Transaction Type,Amount\n01/05/2026,GYM,debit,10.00\n01/09/2026,PAYCHECK,credit,900.00\n")
    txns, _ = load_statement(str(path))
    assert [t.amount for t in txns] == [10.0, -900.0]


def test_friendly_errors(tmp_path):
    with pytest.raises(SubsnitchError, match="can't find"):
        load_statement(str(tmp_path / "missing.csv"))
    xlsx = tmp_path / "s.csv"
    xlsx.write_bytes(b"PK\x03\x04rest")
    with pytest.raises(SubsnitchError, match="Excel"):
        load_statement(str(xlsx))
    pdf = tmp_path / "p.csv"
    pdf.write_bytes(b"%PDF-1.7")
    with pytest.raises(SubsnitchError, match="PDF"):
        load_statement(str(pdf))
    empty = tmp_path / "e.csv"
    empty.write_text("")
    with pytest.raises(SubsnitchError, match="empty"):
        load_statement(str(empty))
    words = tmp_path / "w.csv"
    words.write_text("a,b\nhello,world\nfoo,bar\n")
    with pytest.raises(SubsnitchError, match="couldn't tell which column"):
        load_statement(str(words))


def test_overlapping_files_are_counted_once(tmp_path, rows):
    a, b = tmp_path / "a.csv", tmp_path / "b.csv"
    half = len(rows) // 2
    a.write_bytes(demo.render_csv(rows[: half + 40], "chase"))
    b.write_bytes(demo.render_csv(rows[half:], "amex"))
    txns, infos = load_many([str(a), str(b)])
    assert len(txns) == len(rows)
    assert len(infos) == 2
