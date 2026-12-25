"""How amounts, tables and habits are shown. All data is invented."""
import datetime as dt
import json

import pytest

from subsnitch.cli import main
from subsnitch.detect import Currency, detect, money
from subsnitch.reader import Txn

D = dt.date
START, END = D(2025, 1, 1), D(2025, 12, 20)


def monthly(desc, amount, day, start=START, end=END):
    rows, y, m = [], start.year, start.month
    while D(y, m, day) <= end:
        if D(y, m, day) >= start:
            rows.append((D(y, m, day), desc, amount))
        y, m = (y, m + 1) if m < 12 else (y + 1, 1)
    return rows


def weekly(desc, amount, first=D(2025, 1, 3), end=END):
    rows, d = [], first
    while d <= end:
        rows.append((d, desc, amount))
        d += dt.timedelta(days=7)
    return rows


def txns(rows):
    return [Txn(d, desc, amount, "t.csv", i) for i, (d, desc, amount) in enumerate(sorted(rows))]


def write(path, rows, amount=lambda a: f"{a:.2f}"):
    lines = ["Date,Description,Amount"] + [f'{d.isoformat()},"{desc}",{amount(a)}' for d, desc, a in sorted(rows)]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(path)


def test_each_currency_is_written_with_its_own_decimals():
    assert money(1490, "¥") == "¥1,490" and money(1490, "JPY") == "JPY 1,490" and money(9900, "₩") == "₩9,900"
    assert money(12.5, "$") == "$12.50" and money(649, "kr") == "kr 649.00" and money(5, "CHF") == "CHF 5.00"
    assert money(12.5, Currency("¥", 2)) == "¥12.50"  # a file that does write a decimal part keeps it


def test_a_yen_statement_shows_no_decimal_part(tmp_path, capsys):
    rows = monthly("NETFLIX.COM", 1490, 5) + monthly("SPOTIFY", 980, 9)
    path = write(tmp_path / "s.csv", rows, lambda a: f'"¥{a:,.0f}"')
    assert main([path, "--no-report", "--no-color"]) == 0
    out = capsys.readouterr().out
    assert "¥1,490 " in out and "¥17,880" in out and "¥1,490.00" not in out and ".00" not in out


def test_a_file_that_writes_cents_after_a_yen_sign_keeps_them(tmp_path, capsys):
    path = write(tmp_path / "s.csv", monthly("NETFLIX.COM", 68.50, 5), lambda a: f"¥{a:.2f}")
    assert main([path, "--no-report", "--no-color"]) == 0
    assert "¥68.50" in capsys.readouterr().out


def test_table_columns_line_up_with_a_long_currency_prefix(tmp_path, capsys):
    rows = monthly("NETFLIX.COM", 649.0, 5) + monthly("ZENPAWS PET PLAN", 1234.0, 14) + monthly("SPOTIFY", 119.0, 9)
    path = write(tmp_path / "s.csv", rows, lambda a: f"{a:.2f} kr")
    assert main([path, "--no-report", "--no-color"]) == 0
    lines = capsys.readouterr().out.splitlines()
    head = next(ln for ln in lines if "Per year" in ln and "Merchant" in ln)
    body = [ln for ln in lines if " kr " in ln and ("high" in ln or "medium" in ln)]
    assert len(body) == 3
    # every row's confidence column starts where the header's does
    assert {ln.index(" high") for ln in body} == {head.index("Confidence") + 3}
    assert all(ln[: head.index("Confidence")].rstrip().endswith(".00") for ln in body)


def test_one_refund_is_singular():
    rows = monthly("NETFLIX.COM", 15.0, 7) + [(D(2025, 10, 9), "NETFLIX.COM", -15.0)]
    texts = [fl.text for f in detect(txns(rows)).subscriptions() for fl in f.flags]
    assert any("1 of the last 12 charges was refunded" in t for t in texts)


def test_a_weekly_meal_kit_is_a_subscription_by_name_or_by_being_known():
    rows = weekly("FRESH FORK MEAL KIT", 64.99) + weekly("BLUE APRON 888-278-4349", 71.92, D(2025, 1, 6))
    result = detect(txns(rows))
    assert {f.name for f in result.subscriptions()} == {"Fresh Fork Meal Kit", "Blue Apron"}
    assert result.habits() == []


def test_an_unnamed_weekly_charge_is_a_habit_whose_yearly_cost_is_shown(tmp_path, capsys):
    rows = weekly("GREENLEAF PROVISIONS", 64.99) + weekly("THAI ORCHID AUSTIN TX", 12.50, D(2025, 1, 4))
    rows += monthly("NETFLIX.COM", 15.49, 7)
    result = detect(txns(rows))
    assert {f.name for f in result.habits()} == {"Greenleaf Provisions", "Thai Orchid"}
    assert result.habits_yearly_total == pytest.approx((64.99 + 12.50) * 52)
    assert result.yearly_total == pytest.approx(15.49 * 12)
    path = write(tmp_path / "s.csv", rows)
    assert main([path, "--no-report", "--no-color"]) == 0
    out = capsys.readouterr().out
    assert "Regular habits, probably not subscriptions (not counted above) · $4,029.48 a year" in out
    assert "$3,379.48" in out and "signed up for" in out
    assert main([path, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["habits_yearly_total"] == pytest.approx(4029.48)


def test_no_file_in_the_project_talks_about_how_it_was_checked():
    import pathlib
    import re
    root = pathlib.Path(__file__).resolve().parents[1]
    paths = [p for p in root.rglob("*") if p.is_file() and ".git" not in p.parts and "__pycache__" not in p.parts
             and p.suffix in (".py", ".md", ".toml", ".txt", ".csv")]
    this = pathlib.Path(__file__).resolve()
    pattern = re.compile(r"review|round ?[0-9]", re.I)
    assert [str(p.relative_to(root)) for p in paths if pattern.search(p.name)] == []
    assert [str(p.relative_to(root)) for p in paths
            if p.resolve() != this and pattern.search(p.read_text(encoding="utf-8", errors="replace"))] == []
