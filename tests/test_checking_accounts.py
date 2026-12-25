"""Checking accounts: which sign is spending, two accounts, habits, bills, date order, output files. All data is invented."""
import datetime as dt
import os
import random

import pytest

from subsnitch.cli import analyse, main
from subsnitch.detect import detect
from subsnitch.reader import ReadOptions, Txn, _spend_sign_from_rows, load_many, load_statement

START, END = dt.date(2025, 7, 1), dt.date(2026, 11, 30)


def _months():
    y, m = START.year, START.month
    while (y, m) <= (END.year, END.month):
        yield y, m
        y, m = (y, m + 1) if m < 12 else (y + 1, 1)


def checking_rows(seed=5):
    """A checking account: (date, description, amount) with money out negative."""
    rng = random.Random(seed)
    rows = []
    for y, m in _months():
        rows += [
            (dt.date(y, m, 1), "ZELLE PAYMENT TO OAKWOOD APARTMENTS RENT", -1850.00),
            (dt.date(y, m, 3), "ONLINE TRANSFER TO SAV ...4411", -200.00),
            (dt.date(y, m, 25), "CARD PAYMENT THANK YOU - WEB", -round(rng.uniform(600, 1900), 2)),
            (dt.date(y, m, 9), "ATM WITHDRAWAL 004411 MAIN ST", -60.00),
            (dt.date(y, m, 12), "ATM WITHDRAWAL 004411 MAIN ST", -40.00),
            (dt.date(y, m, 14 + rng.randint(0, 3)), "CITY POWER & LIGHT ELEC BILL", -round(rng.uniform(48, 160), 2)),
            (dt.date(y, m, 20 + rng.randint(-1, 1)), "SPOTIFY USA 877-7781161 NY", -11.99),
            (dt.date(y, m, 8 + rng.randint(0, 2)), "GOOGLE *YouTubePremium g.co/helppay#", -13.99),
            (dt.date(y, m, 15), "ACME CORP DIR DEP PAYROLL PPD ID: 9111111101", 2450.33),
        ]
    return sorted(rows)


def write(path, rows, header=("Date", "Description", "Amount"), fmt="%Y-%m-%d", flip=False, pre=""):
    lines = [",".join(header)] if header else []
    for d, desc, amount in rows:
        lines.append(f'{d.strftime(fmt)},"{desc}",{(-amount if flip else amount):.2f}')
    path.write_text(pre + "\n".join(lines) + "\n", encoding="utf-8")
    return str(path)


# sign detection ---------------------------------------------------------


@pytest.mark.parametrize("flip,want", [(False, "negative"), (True, "positive")])
def test_checking_file_sign_is_not_decided_by_transfer_keywords(tmp_path, flip, want):
    path = write(tmp_path / "checking.csv", checking_rows(), flip=flip)
    txns, info = load_statement(path)
    assert info.spend_sign == want and info.sign_guessed
    names = {f.name for f in detect(txns).subscriptions()}
    assert names == {"Spotify", "YouTube Premium"}


def test_bank_of_america_checking_layout_reads_debits_as_spending(tmp_path):
    rows = checking_rows()
    lines = ['Description,,Summary Amt.', 'Beginning balance as of 07/01/2025,,"1,000.00"', "",
             "Date,Description,Amount,Running Bal."]
    lines += [f'{d.strftime("%m/%d/%Y")},"{s}","{a:,.2f}","5,000.00"' for d, s, a in rows]
    path = tmp_path / "stmt.csv"
    path.write_text("\n".join(lines) + "\n")
    txns, info = load_statement(str(path))
    assert info.layout == "Bank of America checking" and info.spend_sign == "negative"
    assert {f.name for f in detect(txns).subscriptions()} == {"Spotify", "YouTube Premium"}


def test_row_majority_beats_keyword_rows():
    pairs = [("CORNER SHOP", -5.0)] * 1123 + [("ZELLE PAYMENT TO LANDLORD", -900.0)] * 17
    pairs += [("ONLINE TRANSFER TO SAV", -200.0)] * 17 + [("CARD PAYMENT THANK YOU", -700.0)] * 17
    pairs += [("ACME PAYROLL", 2400.0)] * 37 + [("MISC CREDIT", 10.0)] * 18
    assert _spend_sign_from_rows(pairs)[0] == "negative"
    assert _spend_sign_from_rows([(d, -a) for d, a in pairs])[0] == "positive"


def _hard_to_sign_rows():
    # many payments in, few out, no recognisable shop names: the row count points the wrong way
    rows = []
    for y, m in _months():
        rows += [(dt.date(y, m, 4), "ACME CLOUD BACKUP", -6.00)]
        rows += [(dt.date(y, m, d), f"INVOICE {y}{m:02d}{d:02d} CLIENT", 120.0 + d) for d in (3, 9, 16, 22)]
    return rows


def test_other_sign_is_tried_when_nothing_is_found(tmp_path):
    path = write(tmp_path / "s.csv", _hard_to_sign_rows())
    assert load_statement(path)[1].spend_sign == "positive"  # the first guess is wrong here
    result, infos, _ = analyse([path], ReadOptions(), 0.5)
    assert [f.name for f in result.subscriptions()] == ["Acme Cloud Backup"]
    assert infos[0].spend_sign == "negative"
    assert "--spend-sign positive" in infos[0].warnings[0]
    # an explicit choice is never second-guessed
    result, infos, _ = analyse([path], ReadOptions(spend_sign="positive"), 0.5)
    assert not infos[0].warnings and "Acme Cloud Backup" not in [f.name for f in result.shown()]


def test_empty_result_names_the_sign_and_the_flag(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    rows = [(dt.date(2026, 1, d), f"ONE OFF PURCHASE {d}", -10.0 - d) for d in range(1, 20)]
    rows += [(dt.date(2026, 1, 15), "ACME PAYROLL", 900.0)]
    assert main([write(tmp_path / "s.csv", rows), "--no-color", "--no-report"]) == 0
    out = capsys.readouterr().out
    assert "No recurring charges found" in out
    assert "as negative numbers" in out and "--spend-sign positive" in out
    assert "about 1 month" in out


# two accounts are not "overlap" ----------------------------------------


def _card_rows(seed, spotify_desc="SPOTIFY USA 877-7781161 NY"):
    rng = random.Random(seed)
    rows = []
    for y, m in _months():
        rows.append((dt.date(y, m, 5), spotify_desc, -11.99))
        rows.append((dt.date(y, m, 11), "NETFLIX.COM 866-579-7172 CA", -17.99) if seed == 1
                    else (dt.date(y, m, 19), "ADOBE *PHOTOGPHY PLAN", -9.99))
        for _ in range(12):
            rows.append((dt.date(y, m, rng.randint(1, 28)), f"KROGER #{rng.choice(['0432', '0517'])}",
                         -round(rng.uniform(15, 140), 2)))
    return sorted(rows)


def test_same_charge_on_two_cards_is_kept_and_flagged(tmp_path):
    a = write(tmp_path / "card_a.csv", _card_rows(1))
    b = write(tmp_path / "card_b.csv", _card_rows(2), header=("Posted", "Payee", "Amount"), fmt="%m/%d/%Y")
    txns, infos = load_many([a, b])
    assert len(txns) == len(_card_rows(1)) + len(_card_rows(2))
    spotify = [f for f in detect(txns).subscriptions() if f.name.startswith("Spotify")]
    assert len(spotify) == 2
    assert all(any(fl.kind == "duplicate" for fl in f.flags) for f in spotify)


def test_overlapping_exports_of_one_account_still_count_once(tmp_path):
    rows = _card_rows(1)
    a = write(tmp_path / "jan_to_may.csv", [r for r in rows if r[0] <= dt.date(2026, 5, 31)])
    b = write(tmp_path / "mar_to_nov.csv", [r for r in rows if r[0] >= dt.date(2026, 3, 1)])
    txns, infos = load_many([a, b])
    assert len(txns) == len(rows)
    assert any("counted once" in n for i in infos for n in i.notes)
    assert len([f for f in detect(txns).subscriptions() if f.name == "Spotify"]) == 1


# habits and the cut-off date ---------------------------------------------


def _habit_rows(seed=3):
    rng = random.Random(seed)
    rows, d = [], START
    while d <= END:
        if d.weekday() == 0:
            rows.append((d + dt.timedelta(days=rng.choice([0, 0, 0, 1])), "LAUNDRYLOOP WEEKLY PLAN", 9.50))
        if d.weekday() == 3 and rng.random() < 0.7:
            rows.append((d, "CHIPOTLE 1123 COLUMBUS OH", 11.85))
        if d.weekday() == 2 and rng.random() < 0.7:
            rows.append((d, "RIVERSIDE CANTEEN", 8.40))
        if d.weekday() < 5 and rng.random() < 0.85:
            rows.append((d, "STARBUCKS STORE 04412 SEATTLE WA", 5.45))
        if d.day == 7:
            rows.append((d, "NETFLIX.COM 866-579-7172 CA", 17.99))
        d += dt.timedelta(days=1)
    return rows


def test_weekly_habits_are_not_subscriptions_at_any_cut_off():
    rows = _habit_rows()
    for back in range(0, 330, 3):
        end = END - dt.timedelta(days=back)
        result = detect([Txn(d, s, a) for d, s, a in rows if d <= end])
        names = {f.name.split(" ($")[0] for f in result.shown()}
        assert names == {"Laundryloop Weekly Plan", "Netflix"}, (end, names)


def test_restaurant_on_a_perfect_weekly_run_is_still_a_habit():
    rows = [Txn(START + dt.timedelta(days=7 * i), "CHIPOTLE 1123 COLUMBUS OH", 11.85) for i in range(12)]
    assert detect(rows).shown() == []
    rows = [Txn(START + dt.timedelta(days=7 * i), "UBER *ONE MEMBERSHIP", 2.49) for i in range(12)]
    assert [f.name for f in detect(rows).shown()] == ["Uber One"]


# bills ---------------------------------------------------------------


def test_swinging_utility_bill_is_one_entry_and_rent_is_a_bill(tmp_path):
    path = write(tmp_path / "checking.csv", checking_rows())
    txns, _ = load_statement(path)
    result = detect(txns)
    power = [f for f in result.findings if f.name.startswith("City Power")]
    assert len(power) == 1 and power[0].active and power[0].kind == "bill"
    assert power[0].count == len(list(_months()))
    assert 48 * 12 < power[0].yearly < 160 * 12
    bills = {f.name: f for f in result.bills()}
    assert bills["Oakwood Apartments Rent"].yearly == pytest.approx(1850 * 12)
    assert result.stopped() == []
    everything = " ".join(f.name.upper() for f in result.findings)
    for word in ("TRANSFER", "CARD PAYMENT", "ATM", "PAYROLL"):
        assert word not in everything
    assert result.yearly_total == pytest.approx((11.99 + 13.99) * 12)


# day/month order -----------------------------------------------------------


def test_ambiguous_day_month_order(tmp_path):
    rows = [r for r in checking_rows() if r[0].day <= 12]
    sorted_file = write(tmp_path / "sorted.csv", rows, fmt="%d/%m/%Y")
    txns, info = load_statement(sorted_file)
    assert sorted(t.date for t in txns) == sorted(r[0] for r in rows)  # read as day/month
    assert any("day/month" in n for n in info.notes) and not info.warnings

    us_file = write(tmp_path / "us.csv", rows, fmt="%m/%d/%Y")
    txns, info = load_statement(us_file)
    assert sorted(t.date for t in txns) == sorted(r[0] for r in rows) and not info.warnings

    few = [(dt.date(2026, 3, 4), "GYM", -10.0), (dt.date(2026, 5, 6), "GYM", -10.0), (dt.date(2026, 1, 2), "PAY", 5.0)]
    unclear = write(tmp_path / "few.csv", few, fmt="%d/%m/%Y")
    txns, info = load_statement(unclear)
    assert len(info.warnings) == 1 and "--dayfirst" in info.warnings[0]
    txns, info = load_statement(unclear, ReadOptions(dayfirst=True))
    assert not info.warnings and sorted(t.date for t in txns) == sorted(r[0] for r in few)


def test_ambiguous_dates_warning_is_printed(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    few = [(dt.date(2026, 3, 4), "GYM", -10.0), (dt.date(2026, 5, 6), "GYM", -10.0), (dt.date(2026, 1, 2), "PAY", 5.0)]
    main([write(tmp_path / "few.csv", few, fmt="%d/%m/%Y"), "--no-color", "--no-report"])
    assert "--dayfirst" in capsys.readouterr().out


# README and not overwriting other people's files ---------------------


def test_readme_has_no_maintainer_notes_and_helps_beginners():
    here = os.path.dirname(__file__)
    text = open(os.path.join(here, "..", "README.md"), encoding="utf-8").read()
    assert "Maintainer notes" not in text and "<!--" not in text
    assert "never used a terminal" in text.lower()


def test_outputs_do_not_overwrite_files_that_are_not_ours(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "subsnitch-report.html").write_text("my own notes")
    (tmp_path / "subsnitch-demo-statement.csv").write_text("my own data")
    assert main(["--demo", "--no-color"]) == 0
    out = capsys.readouterr().out
    assert (tmp_path / "subsnitch-report.html").read_text() == "my own notes"
    assert (tmp_path / "subsnitch-demo-statement.csv").read_text() == "my own data"
    assert (tmp_path / "subsnitch-report-2.html").exists() and "subsnitch-report-2.html" in out
    assert (tmp_path / "subsnitch-demo-statement-2.csv").exists()
    # a second run reuses its own files and says so
    assert main(["--demo", "--no-color"]) == 0
    out = capsys.readouterr().out
    assert "replaced the report from your last run" in out
    assert not (tmp_path / "subsnitch-report-3.html").exists()
    assert not (tmp_path / "subsnitch-demo-statement-3.csv").exists()
