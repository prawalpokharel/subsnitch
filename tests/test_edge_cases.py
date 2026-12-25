"""Hard cases: payment wording, hostile cells, refunds, rhythms, habits, damaged files, currencies. All data is invented."""
import datetime as dt
import json
import random
import time
import xml.etree.ElementTree as ET

import pytest

from subsnitch import demo
from subsnitch.cli import analyse, main
from subsnitch.detect import detect
from subsnitch.reader import (ReadOptions, Txn, decimal_convention, is_non_spend, load_many, load_statement,
                              parse_amount)

D = dt.date
START, END = D(2025, 1, 1), D(2025, 12, 20)


def monthly(desc, amount, day, start=START, end=END):
    rows, y, m = [], start.year, start.month
    while D(y, m, day) <= end:
        if D(y, m, day) >= start:
            rows.append((D(y, m, day), desc, amount))
        y, m = (y, m + 1) if m < 12 else (y + 1, 1)
    return rows


def every(days, desc, amount, first, end=END):
    rows, d = [], first
    while d <= end:
        rows.append((d, desc, amount))
        d += dt.timedelta(days=days)
    return rows


def shopping(n=120, seed=4, start=START, end=END):
    rng = random.Random(seed)
    span = (end - start).days
    shops = ["TRADER JOE S #188", "SHELL OIL 574", "LOCAL BOOKSHOP", "TARGET 0021"]
    return [(start + dt.timedelta(days=rng.randrange(span)), rng.choice(shops), round(rng.uniform(5, 200), 2))
            for _ in range(n)]


def txns(rows):
    return [Txn(d, desc, amount, "t.csv", i) for i, (d, desc, amount) in enumerate(sorted(rows))]


def write(path, rows, negative_spend=False, amount=lambda a: f"{a:.2f}"):
    lines = ["Date,Description,Amount"]
    for d, desc, a in sorted(rows):
        lines.append(f'{d.isoformat()},"{desc}",{amount(-a if negative_spend else a)}')
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(path)


def names(findings):
    return {f.name for f in findings}


# words about how something was paid do not hide the merchant ------------------------------

KEPT = [
    "PLANET FITNESS AUTOPAY", "NETFLIX.COM RECURRING PAYMENT THANK YOU", "COMCAST CABLE ONLINE PAYMENT",
    "STATE FARM RO 27 AUTOPAY", "PUBLIC STORAGE AUTOPAY", "ATM INSURANCE CO", "SPOTIFY P2A1 AUTOMATIC PAYMENT",
    "SECURITY DEPOSIT BOX FEE", "WIRE MAGAZINE SUBSCRIPTION", "CASHBACK REWARDS CLUB FEE", "RETURN PATH SOFTWARE",
    "TRANSFERWISE PLAN", "TOYOTA FINANCIAL AUTOPAY", "T-MOBILE AUTO PAY", "VERIZON WIRELESS PAYMENTS",
]
SET_ASIDE = [
    "AUTOMATIC PAYMENT - THANK YOU", "CARD PAYMENT THANK YOU - WEB", "ONLINE PAYMENT THANK YOU",
    "CHASE CREDIT CRD AUTOPAY", "ONLINE TRANSFER TO SAV ...4411", "TRANSFER TO CHECKING XX1234",
    "ATM WITHDRAWAL 004411 MAIN ST", "ACME CORP PAYROLL", "ZELLE PAYMENT FROM BOB", "INTEREST CHARGE ON PURCHASES",
]


def test_payment_words_do_not_hide_real_charges():
    rows = []
    for i, desc in enumerate(KEPT + SET_ASIDE):
        rows += monthly(desc, 10.0 + i, 1 + i)
    result = detect(txns(rows))
    found = {f.charges[0].desc for f in result.shown()}
    assert [d for d in KEPT if d not in found] == []
    assert [d for d in SET_ASIDE if d in found] == []
    assert not any(is_non_spend(d) for d in KEPT) and all(is_non_spend(d) for d in SET_ASIDE)


# nothing hangs ----------------------------------------------------------------------------


def test_hostile_cells_are_quick(tmp_path):
    t0 = time.time()
    assert parse_amount("1" + " " * 400 + "x") is None
    assert parse_amount("1" + " " * 100000 + "x") is None
    rows = monthly("NETFLIX.COM", 15.49, 7)
    path = tmp_path / "s.csv"
    lines = ["Date,Description,Amount"] + [f"{d.isoformat()},{desc},{a}" for d, desc, a in rows]
    lines.append("2025-03-03,SHOP," + "1" + " " * 400 + "x")
    lines.append("2025-03-04," + "WORD " * 8000 + ",12.00")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    found, info = load_statement(str(path))
    assert names(detect(found).subscriptions()) == {"Netflix"}
    assert max(len(t.desc) for t in found) <= 400
    assert time.time() - t0 < 10


def test_long_descriptions_are_quick_in_every_pattern():
    from subsnitch import merchants
    t0 = time.time()
    for text in ("UBER " * 32000, "COSTCO" * 32000, "DEBIT CARD " * 32000 + "!", "12 3 " * 32000, "INTEREST " * 32000):
        merchants.lookup(text), merchants.normalize(text), merchants.is_everyday(text), is_non_spend(text[:400])
    assert time.time() - t0 < 10


def test_twenty_thousand_identical_rows_do_not_hang():
    rows = [(D(2025, 5, 5), "CORNER SHOP", 4.25)] * 20000 + monthly("NETFLIX.COM", 15.49, 7)
    rows += [(D(2025, 1, 1) + dt.timedelta(days=i % 300), "BUSY CAFE", 3.5 + (i % 7)) for i in range(20000)]
    t0 = time.time()
    result = detect(txns(rows))
    assert time.time() - t0 < 30
    assert names(result.subscriptions()) == {"Netflix"}


# refunds ----------------------------------------------------------------------------------


def test_a_charge_that_is_always_refunded_costs_nothing():
    rows = monthly("ACME STREAMING PLAN", 20.0, 5) + monthly("ACME STREAMING PLAN", -20.0, 8)
    rows += monthly("NETFLIX.COM", 15.49, 7)
    result = detect(txns(rows))
    acme = next(f for f in result.shown() if f.name.startswith("Acme"))
    assert acme.yearly == 0.0 and acme.refunded == acme.recent == 12
    assert any(fl.kind == "refunded" and "refunded" in fl.text for fl in acme.flags)
    assert result.yearly_total == pytest.approx(15.49 * 12)


def test_a_few_refunds_reduce_the_yearly_cost():
    rows = monthly("NETFLIX.COM", 15.00, 7)
    rows += [(D(2025, 9, 9), "REFUND NETFLIX.COM", -15.00), (D(2025, 10, 9), "NETFLIX.COM", -15.00)]
    netflix = detect(txns(rows)).subscriptions()[0]
    assert (netflix.refunded, netflix.recent) == (2, 12)
    assert netflix.yearly == pytest.approx(150.0)


# two charges are not a subscription, and a store is not renamed to a product ------------------


def test_two_charges_at_a_known_merchant_are_not_a_subscription():
    rows = [(D(2025, 3, 2), "NINTENDO *ESHOP", 59.99), (D(2025, 4, 1), "NINTENDO *ESHOP", 59.99),
            (D(2025, 5, 6), "LINKEDIN JOB AD 4411", 40.00), (D(2025, 6, 5), "LINKEDIN JOB AD 4498", 40.00),
            (D(2025, 7, 7), "NETFLIX.COM", 15.49), (D(2025, 8, 7), "NETFLIX.COM", 15.49)]
    result = detect(txns(rows + shopping()), 0.0)
    assert result.findings == []
    assert names(result.spotted) == {"Netflix"}  # mentioned, never counted


def test_three_charges_are_enough_and_store_names_stay_generic():
    rows = monthly("NINTENDO *ESHOP", 3.99, 4, end=D(2025, 3, 30)) + monthly("LINKEDIN PREMIUM", 39.99, 9)
    result = detect(txns(rows))
    assert names(result.shown()) == {"Nintendo", "LinkedIn"}  # the store's name, not a guessed product
    assert all(f.count >= 3 for f in result.findings)


def test_a_yearly_charge_seen_twice_is_listed_but_never_with_high_confidence():
    rows = [(D(2024, 11, 20), "AMAZON PRIME ANNUAL", 139.0), (D(2025, 11, 20), "AMAZON PRIME ANNUAL", 139.0)]
    prime = detect(txns(rows)).subscriptions()[0]
    assert prime.cadence == "yearly" and prime.confidence_label == "medium"


# sign of an account that is mostly income --------------------------------------------------


def _gig_rows():
    rng = random.Random(2)
    rows = [(START + dt.timedelta(days=rng.randrange(350)),
             rng.choice(["DOORDASH INC DASHER PAY", "UBER USA 6787 EDI PAYMNT", "LYFT INC DRIVER PAY"]),
             -round(rng.uniform(20, 300), 2)) for _ in range(300)]
    rows += monthly("SSA TREAS 310 XXSOC SEC", -1832.00, 3)
    rows += monthly("NETFLIX.COM", 15.49, 7) + monthly("PLANET FITNESS CLUB FEES", 24.99, 17)
    rows += monthly("MINT MOBILE", 15.00, 21)
    return rows


@pytest.mark.parametrize("negative_spend", [True, False])
def test_income_heavy_account_is_read_the_right_way_round(tmp_path, capsys, negative_spend):
    path = write(tmp_path / "gig.csv", _gig_rows(), negative_spend=negative_spend)
    result, infos, _ = analyse([path], ReadOptions(), 0.5)
    assert infos[0].spend_sign == ("negative" if negative_spend else "positive")
    assert {"Netflix", "Planet Fitness"} <= names(result.subscriptions())
    assert not any("Ssa" in f.name or "Soc" in f.name or f.amount > 1000 for f in result.shown())
    assert main([path, "--no-report", "--no-color"]) == 0
    out = capsys.readouterr().out
    assert f"purchases read as the {infos[0].spend_sign} numbers" in out and "--spend-sign" in out


def test_both_signs_are_tried_when_the_rows_give_no_clue(tmp_path):
    # unknown income names on the positive side outnumber the purchases three to one
    rng = random.Random(8)
    rows = [(START + dt.timedelta(days=rng.randrange(350)), f"CLIENT INVOICE {rng.randrange(40)}",
             -round(rng.uniform(50, 900), 2)) for _ in range(150)]
    rows += monthly("NETFLIX.COM", 15.49, 7) + monthly("SPOTIFY USA", 11.99, 12) + monthly("HULU", 9.99, 20)
    path = write(tmp_path / "freelance.csv", rows, negative_spend=True)
    result, infos, _ = analyse([path], ReadOptions(), 0.5)
    assert infos[0].spend_sign == "negative"
    assert names(result.subscriptions()) == {"Netflix", "Spotify", "Hulu"}


# more rhythms -----------------------------------------------------------------------------


def test_every_two_weeks_is_one_charge_not_two_monthly_ones():
    result = detect(txns(every(14, "LAWNCARE PLAN", 60.0, D(2025, 1, 6)) + shopping()))
    (plan,) = result.shown()
    assert plan.cadence == "every 2 weeks" and plan.yearly == pytest.approx(60.0 * 26)
    assert plan.flags == []


def test_every_four_weeks_counts_thirteen_times_a_year():
    result = detect(txns(every(28, "NYTIMES*NYTIMES", 4.0, D(2025, 1, 6)) + monthly("NETFLIX.COM", 15.49, 7)))
    by_name = {f.name: f for f in result.subscriptions()}
    assert by_name["New York Times"].cadence == "every 4 weeks" and by_name["New York Times"].yearly == 52.0
    assert by_name["Netflix"].cadence == "monthly"


def test_every_two_months_and_every_six_months():
    rows = every(61, "AUSTIN WATER DEPT", 71.0, D(2024, 1, 10)) + every(183, "GEICO *AUTO", 612.0, D(2024, 2, 1))
    by_name = {f.name: f for f in detect(txns(rows)).shown()}
    assert by_name["Austin Water Dept"].cadence == "every 2 months"
    assert by_name["Austin Water Dept"].yearly == pytest.approx(71.0 * 6)
    assert by_name["GEICO"].cadence == "every 6 months" and by_name["GEICO"].yearly == pytest.approx(1224.0)


# what the README promises -------------------------------------------------------------------


def test_weekly_restaurant_is_a_habit_and_stays_out_of_the_total(tmp_path, capsys):
    for end in (D(2025, 4, 10), D(2025, 7, 4), D(2025, 10, 9), D(2025, 12, 19)):
        rows = every(7, "THAI ORCHID AUSTIN TX", 12.50, D(2025, 1, 3), end) + monthly("NETFLIX.COM", 15.49, 7, end=end)
        result = detect(txns(rows + shopping(end=end)))
        assert names(result.subscriptions()) == {"Netflix"}
        assert names(result.habits()) == {"Thai Orchid"}
        assert result.yearly_total == pytest.approx(15.49 * 12)
    path = write(tmp_path / "s.csv", rows)
    assert main([path, "--no-report", "--no-color"]) == 0
    out = capsys.readouterr().out
    assert "Regular habits, probably not subscriptions" in out and "projection" in out


def test_a_weekly_plan_is_still_a_subscription():
    result = detect(txns(every(7, "TIDYCAR WASH CLUB", 4.0, D(2025, 1, 3))))
    assert names(result.subscriptions()) == {"Tidycar Wash Club"} and result.habits() == []


@pytest.mark.parametrize("flag,name", [("--out", "notes.html"), ("--card", "card.svg"), ("--out", "notes.txt")])
def test_files_subsnitch_did_not_make_are_never_written_over(tmp_path, monkeypatch, capsys, flag, name):
    monkeypatch.chdir(tmp_path)
    path = write(tmp_path / "s.csv", monthly("NETFLIX.COM", 15.49, 7))
    (tmp_path / name).write_text("my own notes", encoding="utf-8")
    assert main([path, flag, name] + (["--no-report"] if flag == "--card" else [])) == 1
    assert (tmp_path / name).read_text(encoding="utf-8") == "my own notes"
    assert "did not make it" in capsys.readouterr().err


def test_a_statement_is_never_written_over(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    path = write(tmp_path / "statement.csv", monthly("NETFLIX.COM", 15.49, 7))
    before = (tmp_path / "statement.csv").read_bytes()
    assert main([path, "--out", "statement.csv"]) == 1
    assert main([path, "--no-report", "--card", "statement.csv"]) == 0  # becomes statement.csv.svg
    assert (tmp_path / "statement.csv").read_bytes() == before
    assert "will not write over it" in capsys.readouterr().err


def test_its_own_report_and_card_are_replaced(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    path = write(tmp_path / "s.csv", monthly("NETFLIX.COM", 15.49, 7))
    for _ in range(2):
        assert main([path, "--out", "mine.html", "--card", "mine.svg"]) == 0
    assert "Netflix" in (tmp_path / "mine.html").read_text(encoding="utf-8")


# utilities and rent -------------------------------------------------------------------------


def test_gas_utility_and_rent_paid_online_or_by_wire_are_bills():
    rng = random.Random(11)
    rows = [(d, desc, round(rng.uniform(60, 140), 2)) for d, desc, _ in monthly("PACIFIC GAS & ELEC WEB ONLINE", 0, 14)]
    rows += monthly("ONLINE PAYMENT TO OAKWOOD APARTMENTS", 1600.0, 1)
    rows += monthly("WIRE TRANSFER TO LANDLORD LLC", 1450.0, 2) + shopping()
    bills = {f.name: f for f in detect(txns(rows)).bills()}
    assert set(bills) == {"Pacific Gas & Elec Web Online", "Oakwood Apartments", "Landlord LLC"}
    assert bills["Pacific Gas & Elec Web Online"].variable


# what a description may carry into the output ---------------------------------------------


def test_control_characters_and_long_numbers_never_reach_the_output(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    rows = monthly("\x1b[31mEVIL\x1b[0m \x07STREAMING PLAN\x00", 9.0, 3)
    rows += monthly("4111 1111 1111 1111 CLOUD HOSTING", 12.0, 9) + monthly("5500005555555559 VPN PLAN", 5.0, 12)
    path = write(tmp_path / "s.csv", rows)
    assert main([path, "--card", "card.svg", "--no-color"]) == 0
    out = capsys.readouterr().out
    card = (tmp_path / "card.svg").read_text(encoding="utf-8")
    page = (tmp_path / "subsnitch-report.html").read_text(encoding="utf-8")
    ET.fromstring(card)  # still a well-formed image
    for text in (out, card, page):
        assert "\x1b[31m" not in text and "\x07" not in text and "\x00" not in text
        assert "4111" not in text and "5500005555555559" not in text
    assert "Evil Streaming Plan" in out


# --hide-names hides them everywhere ----------------------------------------------------------


def test_hide_names_covers_the_report_the_card_the_screen_and_json(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    path = str(tmp_path / "demo.csv")
    demo.write_demo(path)
    assert main([path, "--hide-names", "--card", "card.svg", "--no-color"]) == 0
    screen = capsys.readouterr().out
    assert main([path, "--hide-names", "--json"]) == 0
    as_json = capsys.readouterr().out
    page = (tmp_path / "subsnitch-report.html").read_text(encoding="utf-8")
    card = (tmp_path / "card.svg").read_text(encoding="utf-8")
    for text in (screen, as_json, page, card):
        for secret in ("Netflix", "Hulu", "Spotify", "Audible", "Adobe", "Tidycar", "Ironworks", "City Electric",
                       "netflix.com", "New York Times"):
            assert secret not in text, secret
    assert "Streaming #1" in screen and json.loads(as_json)["subscriptions_yearly_total"] > 0


# broken and very large files -----------------------------------------------------------------


def test_a_huge_cell_is_cut_not_a_crash(tmp_path):
    lines = ["Date,Description,Amount"] + [f"{d.isoformat()},{desc},{a}" for d, desc, a in monthly("NETFLIX.COM", 15.49, 7)]
    lines.insert(3, "2025-02-02," + "A" * 200000 + ",5.00")
    path = tmp_path / "s.csv"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    found, info = load_statement(str(path))
    assert names(detect(found).subscriptions()) == {"Netflix"}
    assert any("cut short" in n for n in info.notes)


def test_an_unclosed_quote_is_reported_and_does_not_swallow_rows(tmp_path):
    rows = monthly("NETFLIX.COM", 15.49, 7) + monthly("SPOTIFY USA", 11.99, 12)
    lines = ["Date,Description,Amount"] + [f"{d.isoformat()},{desc},{a}" for d, desc, a in sorted(rows)]
    lines.insert(5, '2025-03-01,"JOE\'S 24" PIZZA,18.00')
    lines.insert(9, '2025-05-01,"BROKEN QUOTE CAFE,7.00')
    path = tmp_path / "s.csv"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    found, info = load_statement(str(path))
    assert len(found) == len(rows) + 2  # every line still became a row
    assert any("never closed" in w and "line 10" in w for w in info.warnings)
    assert names(detect(found).subscriptions()) == {"Netflix", "Spotify"}


def test_a_quoted_cell_may_still_run_over_two_lines(tmp_path):
    path = tmp_path / "s.csv"
    path.write_text('Date,Description,Amount\n2025-01-07,"NETFLIX.COM\nLOS GATOS",15.49\n2025-02-07,NETFLIX.COM,15.49\n',
                    encoding="utf-8")
    found, info = load_statement(str(path))
    assert len(found) == 2 and not info.warnings


def test_a_large_file_is_read_in_a_stream(tmp_path):
    path = tmp_path / "big.csv"
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("Date,Description,Amount\n")
        for i in range(120000):
            fh.write(f"2025-{1 + i % 12:02d}-{1 + i % 28:02d},SHOP {i % 500},{5 + i % 90}.25\n")
        for d, desc, a in monthly("NETFLIX.COM", 15.49, 7):
            fh.write(f"{d.isoformat()},{desc},{a}\n")
    t0 = time.time()
    found, info = load_statement(str(path))
    assert info.rows == 120012
    assert "Netflix" in names(detect(found).subscriptions())
    assert time.time() - t0 < 60


# currencies ----------------------------------------------------------------------------------


@pytest.mark.parametrize("text,value", [
    ("₹1,23,456.00", 123456.0), ("CHF 1'234.50", 1234.5), ("12,50 kr", 12.5), ("CA$12.00", 12.0),
    ("-£9.99", -9.99), ("9,99 €", 9.99), ("R$ 1.234,56", 1234.56), ("(US$5.00)", -5.0), ("1 234,56 zł", 1234.56),
    ("01.02.2026", None), ("NETFLIX", None), ("2026-01-03", None),
])
def test_amounts_in_many_currencies(text, value):
    assert parse_amount(text) == value


def test_a_dot_can_group_thousands_when_the_column_says_so():
    assert parse_amount("1.234") == 1.234  # on its own: one and a bit
    column = ["12,50", "1.234", "7,00", "2.500"]
    assert decimal_convention(column) == ","
    assert parse_amount("1.234", ",") == 1234.0
    assert decimal_convention(["1.234", "5.000", "12"]) == ","
    assert decimal_convention(["12.50", "1,234.00"]) == "."


def test_the_files_currency_is_used_in_every_line(tmp_path, capsys):
    rows = monthly("NETFLIX.COM", 15.49, 7, end=D(2025, 6, 30)) + monthly("NETFLIX.COM", 17.99, 7, start=D(2025, 7, 1))
    path = write(tmp_path / "s.csv", rows, amount=lambda a: f'"CHF {a:.2f}"')
    assert main([path, "--no-report", "--no-color"]) == 0
    out = capsys.readouterr().out
    assert "went up from CHF 15.49 to CHF 17.99" in out and "$" not in out
    assert main([path, "--no-report", "--no-color", "--currency", "£"]) == 0
    assert "went up from £15.49 to £17.99" in capsys.readouterr().out


# two different cards are not merged ----------------------------------------------------------


def test_two_cards_with_mostly_the_same_rows_are_two_accounts(tmp_path):
    shared = monthly("NETFLIX.COM", 15.49, 7) + monthly("SPOTIFY USA", 11.99, 12) + monthly("HULU", 9.99, 20)
    a = write(tmp_path / "a.csv", shared + monthly("GYM CLUB DUES", 30.0, 2))
    b = write(tmp_path / "b.csv", shared + monthly("CLOUD HOSTING PLAN", 6.0, 15))
    found, infos = load_many([a, b])
    assert len(found) == 2 * (len(shared) + 12)
    assert not any("counted once" in n for i in infos for n in i.notes)
    again = write(tmp_path / "a-again.csv", shared + monthly("GYM CLUB DUES", 30.0, 2))
    found, infos = load_many([a, again])
    assert len(found) == len(shared) + 12


# packaging -----------------------------------------------------------------------------------


def test_package_metadata_and_readme_are_honest():
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[1]
    project = (root / "pyproject.toml").read_text(encoding="utf-8")
    assert "authors" in project and "[project.urls]" in project
    readme = (root / "README.md").read_text(encoding="utf-8")
    assert "subsnitch-cli" in readme and "unrelated" in readme
    assert "projection" in readme
    for gone in ("400 such statements", "99.6%", "even when you go every week", "never writes over a file it did not make:"):
        assert gone not in readme
