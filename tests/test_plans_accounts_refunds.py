"""Several plans at one merchant, several accounts, currency scale, skipped rows, part refunds. All data is invented."""
import datetime as dt
import random

import pytest

from subsnitch.cli import analyse, main
from subsnitch.detect import detect
from subsnitch.reader import ReadOptions, Txn, decimal_convention, load_many, parse_amount

D = dt.date
START, END = D(2025, 1, 1), D(2025, 12, 20)


def monthly(desc, amount, day, start=START, end=END):
    rows, y, m = [], start.year, start.month
    while D(y, m, day) <= end:
        if D(y, m, day) >= start:
            rows.append((D(y, m, day), desc, amount))
        y, m = (y, m + 1) if m < 12 else (y + 1, 1)
    return rows


def weekly_shop(name, start=START, end=END):
    rows, d = [], start
    while d <= end:
        rows.append((d, name, 10.25 + d.day))
        d += dt.timedelta(days=7)
    return rows


def txns(rows):
    return [Txn(d, desc, amount, "t.csv", i) for i, (d, desc, amount) in enumerate(sorted(rows))]


def write(path, rows, amount=lambda a: f"{a:.2f}"):
    lines = ["Date,Description,Amount"] + [f'{d.isoformat()},"{desc}",{amount(a)}' for d, desc, a in sorted(rows)]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(path)


# several same-price charges a month at one merchant ---------------------------------------


@pytest.mark.parametrize("days", [(2, 11, 19), (2, 5, 8), (1, 15, 28), (3, 9, 13, 18)])
def test_same_price_subscriptions_at_one_merchant_are_each_found(days):
    rows = [r for day in days for r in monthly("APPLE.COM/BILL", 9.99, day)]
    result = detect(txns(rows + monthly("SPOTIFY USA", 11.99, 20)))
    apple = [f for f in result.subscriptions() if f.name.startswith("Apple")]
    assert len(apple) == len(days) and all(f.count >= 11 and f.cadence == "monthly" for f in apple)
    assert result.yearly_total == pytest.approx(9.99 * 12 * len(days) + 11.99 * 12)
    texts = [fl.text for f in apple for fl in f.flags if fl.text]
    assert len(texts) == 1 and f"is charged {len(days)} times a month" in texts[0]


def test_three_charges_a_month_at_an_unknown_merchant_too():
    rows = [r for day in (2, 11, 23) for r in monthly("ACME CLOUD HOSTING", 6.0, day)]
    assert len(detect(txns(rows)).subscriptions()) == 3


def test_same_price_shopping_on_random_days_is_still_not_a_subscription():
    rng = random.Random(6)
    rows = [(START + dt.timedelta(days=rng.randrange(350)), "CORNER BAKERY", 4.50) for _ in range(36)]
    assert detect(txns(rows + monthly("NETFLIX.COM", 15.49, 7)), 0.0).subscriptions()[0].name == "Netflix"
    assert len(detect(txns(rows)).subscriptions()) == 0


def test_the_same_subscription_on_three_cards(tmp_path):
    paths = [write(tmp_path / f"card{i}.csv", monthly("NETFLIX.COM", 15.49, day) + weekly_shop(f"SHOP {i}"))
             for i, day in enumerate((3, 12, 22))]
    result, _, _ = analyse(paths, ReadOptions(), 0.5)
    netflix = [f for f in result.subscriptions() if f.name.startswith("Netflix")]
    assert len(netflix) == 3 and result.yearly_total == pytest.approx(15.49 * 36)
    assert any("charged 3 times a month" in fl.text for f in netflix for fl in f.flags)


# "large" depends on the currency ------------------------------------------------------------


@pytest.mark.parametrize("currency", ["₹", "kr"])
def test_a_streaming_price_in_a_small_unit_currency_is_not_a_bill(tmp_path, capsys, currency):
    rows = monthly("NETFLIX.COM", 649.0, 5) + monthly("SPOTIFY", 119.0, 9) + monthly("ZENPAWS PET PLAN", 1234.0, 14)
    fmt = (lambda a: f'"{currency}{a:,.2f}"') if currency == "₹" else (lambda a: f"{a:.2f} {currency}")
    result, _, cur = analyse([write(tmp_path / "s.csv", rows, fmt)], ReadOptions(), 0.5)
    assert cur == currency and result.bills() == []
    assert {f.name for f in result.subscriptions()} == {"Netflix", "Spotify", "Zenpaws Pet Plan"}


def test_large_fixed_charges_are_still_bills_and_known_services_never_are():
    rows = monthly("OAKWOOD HOMES", 1500.0, 1) + monthly("ADOBE *CREATIVE CLOUD", 329.0, 4)
    result = detect(txns(rows))
    assert {f.name for f in result.bills()} == {"Oakwood Homes"}
    assert {f.name for f in result.subscriptions()} == {"Adobe"}
    in_rupees = detect(txns(monthly("OAKWOOD HOMES", 1500.0, 1) + monthly("CITY FLATS", 40000.0, 2)), currency="₹")
    assert {f.name for f in in_rupees.bills()} == {"City Flats"}


# each account is judged against its own last date -------------------------------------------


def test_a_card_whose_export_ends_earlier_is_not_called_stopped(tmp_path):
    a = write(tmp_path / "a.csv", monthly("NETFLIX.COM", 15.49, 7, end=D(2025, 8, 20)) + weekly_shop("SHOP A", end=D(2025, 8, 20)))
    b = write(tmp_path / "b.csv", monthly("SPOTIFY USA", 11.99, 12) + weekly_shop("SHOP B"))
    result, _, _ = analyse([a, b], ReadOptions(), 0.5)
    assert {f.name for f in result.subscriptions()} == {"Netflix", "Spotify"} and result.stopped() == []


def test_a_subscription_that_really_stopped_is_still_called_stopped(tmp_path):
    a = write(tmp_path / "a.csv", monthly("NETFLIX.COM", 15.49, 7, end=D(2025, 5, 20)) + weekly_shop("SHOP A", end=D(2025, 8, 20)))
    b = write(tmp_path / "b.csv", monthly("SPOTIFY USA", 11.99, 12) + weekly_shop("SHOP B"))
    result, _, _ = analyse([a, b], ReadOptions(), 0.5)
    assert {f.name for f in result.stopped()} == {"Netflix"}


def test_statements_that_follow_one_another_are_one_account(tmp_path):
    rows = monthly("NETFLIX.COM", 15.49, 7) + weekly_shop("SHOP A")
    cuts = [D(2025, 1, 1), D(2025, 4, 1), D(2025, 7, 1), D(2025, 10, 1), D(2026, 1, 1)]
    paths = [write(tmp_path / f"q{i}.csv", [r for r in rows if lo <= r[0] < hi])
             for i, (lo, hi) in enumerate(zip(cuts, cuts[1:]))]
    found, _ = load_many(paths)
    assert len({t.account for t in found}) == 1
    (netflix,) = detect(found).subscriptions()
    assert netflix.count == 12 and netflix.active


# amounts and rounding ------------------------------------------------------------------------


def test_a_number_that_starts_with_zero_is_never_thousands():
    column = ["-0.649", "-0.119", "-1.234"]
    assert decimal_convention(column) == "."
    assert [parse_amount(v, decimal_convention(column)) for v in column] == [-0.649, -0.119, -1.234]
    assert parse_amount("0,649", ".") == 0.649 and parse_amount("1234.567", ",") == 1234.567
    assert parse_amount("1.234", ",") == 1234.0 and parse_amount("12.345", decimal_convention(["12.345", "1.200"])) == 12345.0


def test_the_monthly_figure_is_the_yearly_total_to_the_cent_over_twelve(tmp_path, capsys):
    rows = (monthly("NETFLIX.COM", 17.99, 3) + monthly("SPOTIFY USA", 11.99, 9) + monthly("HULU", 13.99, 14)
            + monthly("ADOBE", 9.99, 20) + monthly("PATREON", 5.0, 24) + monthly("PLANET FITNESS", 24.99, 27))
    result = detect(txns(rows))
    assert result.yearly_total == pytest.approx(1007.40) and result.monthly_total == 83.95
    assert main([write(tmp_path / "s.csv", rows), "--no-report", "--no-color"]) == 0
    out = capsys.readouterr().out
    assert "That is $83.95 a month ($1,007.40 a year to the cent)" in out


# rows that were left out are always mentioned ------------------------------------------------


def test_skipped_rows_and_cut_lines_are_reported_without_verbose(tmp_path, capsys):
    lines = ["Date,Description,Amount"] + [f"{d.isoformat()},{desc},{a}" for d, desc, a in monthly("NETFLIX.COM", 15.49, 7)]
    lines += ["soon,MYSTERY SHOP,5.00", "13/45/2025,OTHER SHOP,6.00", "2025-03-03,NO AMOUNT SHOP,n/a",
              "2025-02-02," + "A" * 200000 + ",5.00"]
    path = tmp_path / "s.csv"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert main([str(path), "--no-report", "--no-color"]) == 0
    out = capsys.readouterr().out
    assert "4 rows were left out (2 with no date I could read, 1 with no amount I could read, 1 with too few columns)" in out
    assert "1 over-long line was cut short" in out
    assert main([str(path), "--json"]) == 0
    assert '"no date I could read": 2' in capsys.readouterr().out


def test_a_clean_file_prints_no_skipped_line(tmp_path, capsys):
    assert main([write(tmp_path / "s.csv", monthly("NETFLIX.COM", 15.49, 7)), "--no-report", "--no-color"]) == 0
    assert "left out" not in capsys.readouterr().out


# part refunds --------------------------------------------------------------------------------


def test_a_part_refund_is_taken_off_the_yearly_cost():
    rows = monthly("ACME FITNESS CLUB", 54.99, 5) + [(D(2025, 11, 12), "ACME FITNESS CLUB REFUND", -20.00)]
    (club,) = detect(txns(rows)).subscriptions()
    assert club.refunded == 0 and club.refunded_amount == 20.0
    assert club.yearly == pytest.approx(54.99 * 12 - 20.0, abs=0.02)
    assert any("$20.00 of the $659.88 charged" in fl.text for fl in club.flags)


def test_a_small_credit_from_a_store_is_not_a_refund_of_a_subscription():
    rows = monthly("APPLE.COM/BILL", 9.99, 5) + [(D(2025, 11, 12), "APPLE.COM/BILL", -2.99)]
    (apple,) = detect(txns(rows)).subscriptions()
    assert apple.refunded_amount == 0.0 and apple.yearly == pytest.approx(119.88)
