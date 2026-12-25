"""Accuracy on made-up statements with known planted subscriptions."""
import collections
import datetime as dt
import json
import os

import pytest

from subsnitch import demo
from subsnitch.cli import main
from subsnitch.detect import detect
from subsnitch.reader import Txn, load_statement
from subsnitch.render import render_card, render_html

FIXTURE = os.path.join(os.path.dirname(__file__), "..", "examples", "statement.csv")
README_ACCURACY = (312, 0, 0)  # planted charges found, false alarms, planted charges missed


def _keys(findings):
    return collections.Counter((f.name.split(" ($")[0], f.cadence) for f in findings)


def _truth_keys(truth):
    return collections.Counter((t.name, t.cadence) for t in truth)


@pytest.fixture(scope="module")
def fixture_result():
    txns, _ = load_statement(FIXTURE)
    return detect(txns)


def test_fixture_matches_the_generator():
    rows, _ = demo.generate()
    with open(FIXTURE, "rb") as fh:
        assert fh.read() == demo.render_csv(rows, "chase")


def test_fixture_finds_exactly_the_planted_charges(fixture_result):
    _, truth = demo.generate()
    assert _keys(fixture_result.shown()) == _truth_keys(truth)


def test_fixture_has_no_groceries_fuel_or_coffee(fixture_result):
    names = " ".join(f.name.upper() for f in fixture_result.findings)
    for word in ("KROGER", "TRADER", "GREENLEAF", "SHELL", "CHEVRON", "STARBUCKS", "BLUE BOTTLE", "AMZN",
                 "UBER", "CVS", "TARGET", "PARKING", "BARBER"):
        assert word not in names


def test_fixture_totals_and_flags(fixture_result):
    r = fixture_result
    by = {f.name.split(" ($")[0]: f for f in r.shown()}
    assert by["Netflix"].amount == 17.99 and by["Netflix"].yearly == pytest.approx(215.88)
    assert by["Tidycar Wash Club"].yearly == pytest.approx(208.0)
    assert by["Pureclean Filter Club"].yearly == pytest.approx(116.0)
    assert by["Amazon Prime"].yearly == pytest.approx(139.0)
    assert {fl.kind for fl in by["Netflix"].flags} == {"price_increase"}
    assert {fl.kind for fl in by["Audible"].flags} == {"trial_converted"}
    hulu = [f for f in r.shown() if f.name.startswith("Hulu")]
    assert len(hulu) == 2 and all(any(fl.kind == "duplicate" for fl in f.flags) for f in hulu)
    assert not by["Ironworks Climbing Gym"].active
    assert by["City Electric Utility"].kind == "bill" and by["City Electric Utility"].variable
    subs = r.subscriptions()
    assert r.yearly_total == pytest.approx(sum(f.yearly for f in subs))
    assert by["New York Times"].cadence == "every 4 weeks" and by["New York Times"].yearly == pytest.approx(52.0)
    assert r.yearly_total == pytest.approx(1449.68)
    assert r.monthly_total == pytest.approx(r.yearly_total / 12, abs=0.01)
    assert all(0 <= f.confidence <= 1 for f in r.findings)
    # a yearly charge seen only twice is never rated better than medium
    assert all(f.confidence_label == ("medium" if f.count < 3 else "high") for f in subs)


def test_precision_and_recall_across_many_statements(tmp_path):
    tp = fp = fn = 0
    for seed in range(100, 124):
        rows, truth = demo.generate(seed=seed, months=13 + seed % 6)
        style = demo.STYLES[seed % len(demo.STYLES)]
        path = tmp_path / f"{seed}.csv"
        path.write_bytes(demo.render_csv(rows, style))
        got = _keys(detect(load_statement(str(path))[0]).shown())
        want = _truth_keys(truth)
        for key in set(got) | set(want):
            tp += min(got[key], want[key])
            fp += max(0, got[key] - want[key])
            fn += max(0, want[key] - got[key])
    precision, recall = tp / (tp + fp), tp / (tp + fn)
    print(f"precision={precision:.3f} recall={recall:.3f} (tp={tp} fp={fp} fn={fn})")
    # the README quotes these counts, so a change here has to change the README too
    assert (tp, fp, fn) == README_ACCURACY, (tp, fp, fn)
    readme = open(os.path.join(os.path.dirname(FIXTURE), "..", "README.md"), encoding="utf-8").read()
    assert f"found {tp} of the {tp + fn} planted charges" in readme
    assert f"{fp} false alarm" in readme
    assert precision >= 0.97
    assert recall >= 0.97


def test_ordinary_shopping_alone_reports_nothing():
    rows, _ = demo.generate(seed=11)
    planted = ("NETFLIX", "SPOTIFY", "HULU", "AUDIBLE", "APPLE.COM", "ADOBE", "NYTIMES", "IRONWORKS", "TIDYCAR",
               "PURECLEAN", "AMAZON PRIME", "CITY ELECTRIC")
    noise = [Txn(d, x, a) for d, x, a in rows if not any(p in x.upper() for p in planted)]
    assert len(noise) > 300
    assert detect(noise).shown() == []


def test_small_cases():
    def series(desc, amount, start, step, n):
        return [Txn(start + dt.timedelta(days=step * i), desc, amount) for i in range(n)]

    base = dt.date(2026, 1, 3)
    r = detect(series("ACME CLOUD BACKUP", 6.0, base, 30, 6))
    assert [(f.cadence, f.yearly) for f in r.shown()] == [("monthly", 72.0)]
    r = detect(series("ACME CLOUD BACKUP", 6.0, base, 7, 8))
    assert [(f.cadence, f.yearly) for f in r.shown()] == [("weekly", 312.0)]
    r = detect(series("ACME CLOUD BACKUP", 50.0, base, 365, 2) + series("FILLER SHOP", 3.0, base, 11, 3))
    assert [(f.cadence, f.yearly) for f in r.shown()] == [("yearly", 50.0)]
    # two charges are not enough for an unknown merchant, and refunds are ignored
    assert detect(series("ACME CLOUD BACKUP", 6.0, base, 30, 2)).shown() == []
    assert detect(series("ACME CLOUD BACKUP", -6.0, base, 30, 6)).shown() == []
    # card payments recur but are not charges
    assert detect(series("AUTOMATIC PAYMENT - THANK YOU", 500.0, base, 30, 6)).shown() == []
    # rent is listed as a bill, outside the subscription total
    r = detect(series("OAKWOOD APARTMENTS RENT", 1800.0, base, 30, 6))
    assert r.yearly_total == 0 and [f.kind for f in r.shown()] == ["bill"]
    assert detect([]).shown() == []


def test_card_can_hide_merchant_names(fixture_result):
    named = render_card(fixture_result)
    hidden = render_card(fixture_result, hide_names=True)
    assert "Audible" in named and "$1,450" in named
    for f in fixture_result.subscriptions():
        assert f.name.split(" (")[0] not in hidden
    assert "$1,450" in hidden


def test_report_escapes_text_from_the_statement():
    base = dt.date(2026, 1, 3)
    txns = [Txn(base + dt.timedelta(days=30 * i), "<script>alert(1)</script> CLUB", 9.0) for i in range(6)]
    page = render_html(detect(txns), [])
    assert "<script>alert(1)" not in page and "&lt;script&gt;" in page.lower()
    assert "http://" not in page.replace("http://www.w3.org/2000/svg", "")


def test_cli_end_to_end(tmp_path, capsys):
    out = tmp_path / "report.html"
    card = tmp_path / "card.svg"
    assert main([FIXTURE, "--out", str(out), "--card", str(card), "--hide-names", "--no-color"]) == 0
    text = capsys.readouterr().out
    assert "Streaming #1" in text and "a year" in text and "not give financial advice" in text
    page = out.read_text(encoding="utf-8")
    assert page.startswith("<!doctype html>")
    for hidden in (text, page, card.read_text(encoding="utf-8")):
        assert "Netflix" not in hidden

    assert main([FIXTURE, "--no-report", "--no-color"]) == 0
    assert "Netflix" in capsys.readouterr().out

    assert main([FIXTURE, "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["subscriptions_yearly_total"] == pytest.approx(1449.68)

    assert main([str(tmp_path / "nope.csv")]) == 1
    assert "can't find" in capsys.readouterr().err
    assert main([]) == 2
