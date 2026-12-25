"""Make a realistic but entirely made-up card statement.

Used by `subsnitch --demo` and by the tests. Every merchant row is synthetic,
and the list of planted recurring charges is returned so accuracy can be measured.
"""

from __future__ import annotations

import calendar
import csv
import io
import random
import string
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import List, Optional, Tuple

Row = Tuple[date, str, float]  # date, description, amount (positive = purchase)


@dataclass
class Planted:
    name: str
    cadence: str
    amount: float
    kind: str = "subscription"
    active: bool = True
    flags: List[str] = field(default_factory=list)


def _ref(rng: random.Random, n: int = 9) -> str:
    return "".join(rng.choice(string.ascii_uppercase + string.digits) for _ in range(n))


def _month_add(d: date, months: int, day: Optional[int] = None) -> date:
    y, m = divmod(d.year * 12 + d.month - 1 + months, 12)
    m += 1
    day = day or d.day
    return date(y, m, min(day, calendar.monthrange(y, m)[1]))


def _drift(rng: random.Random) -> int:
    return rng.choice([0, 0, 0, 0, 1, 1, 2, -1])


def generate(seed: int = 7, months: int = 14, end: date = date(2026, 11, 30)) -> Tuple[List[Row], List[Planted]]:
    rng = random.Random(seed)
    start = _month_add(end, -months, 1)
    rows: List[Row] = []
    truth: List[Planted] = []

    def monthly(desc, amount, day, first_month=0, last_month=None, step=1):
        """desc and amount may be callables taking the occurrence number."""
        out = []
        k = 0
        m = first_month
        while True:
            d = _month_add(start, m, day) + timedelta(days=_drift(rng))
            if d > end or (last_month is not None and m > last_month):
                break
            if d >= start:
                text = desc(k) if callable(desc) else desc
                amt = amount(k) if callable(amount) else amount
                rows.append((d, text, round(amt, 2)))
                out.append(d)
            k += 1
            m += step
        return out

    # --- planted recurring charges -------------------------------------
    hike_at = rng.randint(5, months - 3)
    monthly("NETFLIX.COM 866-579-7172 CA", lambda k: 15.49 if k < hike_at else 17.99, rng.randint(2, 27))
    truth.append(Planted("Netflix", "monthly", 17.99, flags=["price_increase"]))

    monthly("SPOTIFY USA 877-7781161 NY", 11.99, rng.randint(2, 27))
    truth.append(Planted("Spotify", "monthly", 11.99))

    # the same service billed twice, once direct and once through PayPal
    d1 = rng.randint(2, 12)
    monthly("HULU 877-8244858 CA", 9.99, d1)
    monthly("PAYPAL *HULU 402-935-7733 CA", 9.99, d1 + rng.randint(9, 14))
    truth.append(Planted("Hulu", "monthly", 9.99, flags=["duplicate"]))
    truth.append(Planted("Hulu", "monthly", 9.99, flags=["duplicate"]))

    # a 99 cent trial that quietly became a full-price plan
    trial_month = rng.randint(3, months - 5)
    trial_day = rng.randint(3, 24)
    rows.append((_month_add(start, trial_month, trial_day), f"Audible*{_ref(rng)} Amzn.com/bill NJ", 0.99))
    monthly(lambda k: f"Audible*{_ref(rng)} Amzn.com/bill NJ", 14.95, trial_day, first_month=trial_month + 1)
    truth.append(Planted("Audible", "monthly", 14.95, flags=["trial_converted"]))

    monthly("APPLE.COM/BILL 866-712-7753 CA", 2.99, rng.randint(2, 27))
    truth.append(Planted("Apple (App Store, iCloud, Apple TV+)", "monthly", 2.99))
    for _ in range(rng.randint(3, 5)):  # one-off app purchases on the same descriptor
        d = start + timedelta(days=rng.randrange((end - start).days))
        rows.append((d, "APPLE.COM/BILL 866-712-7753 CA", rng.choice([0.99, 1.99, 4.99, 6.99, 19.99])))

    monthly("ADOBE *PHOTOGPHY PLAN 408-536-6000 CA", 9.99, rng.randint(2, 27))
    truth.append(Planted("Adobe", "monthly", 9.99))

    # every four weeks
    d = start + timedelta(days=rng.randint(0, 20))
    while d <= end:
        rows.append((d + timedelta(days=rng.choice([0, 0, 0, 1])), "NYTIMES*NYTIMES DISC 800-698-4637 NY", 4.00))
        d += timedelta(days=28)
    truth.append(Planted("New York Times", "every 4 weeks", 4.00))

    # a gym membership that was cancelled part-way through
    monthly("IRONWORKS CLIMBING GYM  ROUND ROCK   TX", 65.00, rng.randint(2, 27), last_month=months - 6)
    truth.append(Planted("Ironworks Climbing Gym", "monthly", 65.00, active=False))

    # weekly
    d = start + timedelta(days=rng.randint(0, 6))
    while d <= end:
        rows.append((d + timedelta(days=rng.choice([0, 0, 0, 0, 1])), "TIDYCAR WASH CLUB 512-555-0142 TX", 4.00))
        d += timedelta(days=7)
    truth.append(Planted("Tidycar Wash Club", "weekly", 4.00))

    # quarterly
    monthly(lambda k: f"PURECLEAN FILTER CLUB {_ref(rng, 7)}", 29.00, rng.randint(2, 27),
            first_month=rng.randint(0, 2), step=3)
    truth.append(Planted("Pureclean Filter Club", "quarterly", 29.00))

    # yearly, seen twice
    monthly(lambda k: f"AMAZON PRIME*{_ref(rng)} Amzn.com/bill WA", 139.00, rng.randint(2, 27),
            first_month=rng.randint(0, max(0, months - 13)), step=12)
    truth.append(Planted("Amazon Prime", "yearly", 139.00))

    # a household bill whose amount moves around
    monthly("CITY ELECTRIC UTILITY 800-555-0199 TX", lambda k: rng.uniform(71, 96), rng.randint(2, 27))
    truth.append(Planted("City Electric Utility", "monthly", 0.0, kind="bill"))

    # --- ordinary spending that must not be reported ---------------------
    def scatter(per_month, desc, amount):
        n = int(per_month * months * rng.uniform(0.8, 1.2))
        for _ in range(n):
            d = start + timedelta(days=rng.randrange((end - start).days + 1))
            text = desc() if callable(desc) else desc
            rows.append((d, text, round(amount(), 2)))

    scatter(4.5, lambda: f"KROGER #{rng.choice(['0432', '0432', '0517'])} AUSTIN TX", lambda: rng.uniform(22, 165))
    scatter(2.0, "TRADER JOE S #188 AUSTIN TX", lambda: rng.uniform(18, 95))
    scatter(1.5, "GREENLEAF MARKET AUSTIN TX", lambda: rng.uniform(9, 60))
    scatter(3.0, lambda: f"SHELL OIL {rng.randint(10**10, 10**11 - 1)} AUSTIN TX", lambda: rng.uniform(28, 62))
    scatter(1.2, "CHEVRON 0093817 ROUND ROCK TX", lambda: rng.uniform(25, 58))
    scatter(6.0, "STARBUCKS STORE 08841 AUSTIN TX", lambda: rng.choice([4.75, 5.45, 5.95, 6.25, 9.9, 11.4]))
    scatter(7.0, "SQ *BLUE BOTTLE COFFEE Austin TX", lambda: rng.choice([5.25, 5.25, 5.25, 10.5, 8.75]))
    scatter(5.0, lambda: f"AMZN Mktp US*{_ref(rng)} Amzn.com/bill WA", lambda: rng.uniform(6, 120))
    scatter(3.0, "UBER *TRIP HELP.UBER.COM CA", lambda: rng.uniform(8, 41))
    scatter(1.0, "CVS/PHARMACY #07213 AUSTIN TX", lambda: rng.uniform(4, 48))
    scatter(1.3, "TARGET 00021873 AUSTIN TX", lambda: rng.uniform(12, 140))
    scatter(4.0, "CITY OF AUSTIN PARKING METER", lambda: rng.choice([2.0, 2.0, 3.0, 4.0]))
    scatter(0.9, "BARKS AND RECREATION PET SUPPLY", lambda: rng.uniform(21, 74))
    scatter(1.1, "LUCKY DRAGON NOODLE HOUSE", lambda: rng.uniform(14, 66))
    restaurants = ["TST* THE SALTY PIG", "TST* VERDE TAQUERIA", "SQ *NIGHT OWL DINER", "TORCHYS TACOS 114",
                   "HOME SLICE PIZZA", "RAMEN TATSU-YA", "THE ALAMO DRAFTHOUSE", "BOOKPEOPLE AUSTIN TX"]
    scatter(5.0, lambda: rng.choice(restaurants), lambda: rng.uniform(11, 88))
    # a barber visited every five to eight weeks, always the same price
    d = start + timedelta(days=rng.randint(0, 30))
    while d <= end:
        rows.append((d, "SQ *FADE FACTORY BARBERS Austin TX", 35.00))
        d += timedelta(days=rng.randint(37, 58))

    # card payments (money in)
    for m in range(1, months + 1):
        d = _month_add(start, m, 3)
        if d <= end:
            rows.append((d, "AUTOMATIC PAYMENT - THANK YOU", -round(rng.uniform(900, 2400), 2)))

    rows = [r for r in rows if start <= r[0] <= end]
    rows.sort(key=lambda r: (r[0], r[1]))
    return rows, truth


STYLES = ("chase", "amex", "apple", "capitalone", "citi", "bofa", "generic", "european", "headerless", "utf16")


def render_csv(rows: List[Row], style: str = "chase") -> bytes:
    """Write the rows the way a particular bank lays out its export."""
    buf = io.StringIO(newline="")
    w = csv.writer(buf, lineterminator="\r\n" if style in ("chase", "utf16") else "\n")
    us = lambda d: d.strftime("%m/%d/%Y")  # noqa: E731
    if style == "chase":
        w.writerow(["Transaction Date", "Post Date", "Description", "Category", "Type", "Amount", "Memo"])
        for d, desc, amt in rows:
            w.writerow([us(d), us(d + timedelta(days=1)), desc, "", "Payment" if amt < 0 else "Sale", f"{-amt:.2f}", ""])
    elif style == "amex":
        w.writerow(["Date", "Description", "Card Member", "Account #", "Amount"])
        for d, desc, amt in rows:
            w.writerow([us(d), desc, "SAM EXAMPLE", "-00000", f"{amt:.2f}"])
    elif style == "apple":
        w.writerow(["Transaction Date", "Clearing Date", "Description", "Merchant", "Category", "Type",
                    "Amount (USD)", "Purchased By"])
        for d, desc, amt in rows:
            w.writerow([us(d), us(d + timedelta(days=1)), desc, desc, "Other",
                        "Payment" if amt < 0 else "Purchase", f"{amt:.2f}", "Sam Example"])
    elif style == "capitalone":
        w.writerow(["Transaction Date", "Posted Date", "Card No.", "Description", "Category", "Debit", "Credit"])
        for d, desc, amt in rows:
            w.writerow([d.isoformat(), (d + timedelta(days=1)).isoformat(), "0000", desc, "Other",
                        f"{amt:.2f}" if amt >= 0 else "", f"{-amt:.2f}" if amt < 0 else ""])
    elif style == "citi":
        w.writerow(["Status", "Date", "Description", "Debit", "Credit"])
        for d, desc, amt in rows:
            w.writerow(["Cleared", us(d), desc, f"{amt:.2f}" if amt >= 0 else "", f"{amt:.2f}" if amt < 0 else ""])
    elif style == "bofa":
        w.writerow(["Description", "", "Summary Amt."])
        w.writerow(["Beginning balance as of 01/01/2025", "", "4,210.55"])
        w.writerow(["Total credits", "", "9,000.00"])
        w.writerow([])
        w.writerow(["Date", "Description", "Amount", "Running Bal."])
        bal = 4210.55
        for d, desc, amt in rows:
            bal -= amt
            w.writerow([us(d), "CHECKCARD " + d.strftime("%m%d") + " " + desc, f"{-amt:,.2f}", f"{bal:,.2f}"])
    elif style == "generic":
        w.writerow(["Posted", "Reference", "Payee Details", "Amount", "Balance"])
        bal = 2500.0
        for i, (d, desc, amt) in enumerate(rows):
            bal -= amt
            w.writerow([d.strftime("%d %b %Y"), 700000 + i, desc, f"${amt:,.2f}" if amt >= 0 else f"(${-amt:,.2f})",
                        f"${bal:,.2f}"])
    elif style == "european":
        w = csv.writer(buf, delimiter=";", lineterminator="\n")
        w.writerow(["Buchungstag", "Verwendungszweck", "Betrag", "Währung"])
        for d, desc, amt in rows:
            w.writerow([d.strftime("%d.%m.%Y"), desc, f"{-amt:,.2f}".replace(",", "X").replace(".", ",").replace("X", "."),
                        "EUR"])
    elif style == "headerless":
        for d, desc, amt in rows:
            w.writerow([d.isoformat(), f"{-amt:.2f}", desc])
    elif style == "utf16":
        w.writerow(["Date", "Description", "Amount"])
        for d, desc, amt in rows:
            w.writerow([us(d), desc, f"{-amt:.2f}"])
        return buf.getvalue().encode("utf-16")
    else:
        raise ValueError(f"unknown style {style!r}")
    text = buf.getvalue()
    return text.encode("cp1252") if style == "european" else text.encode("utf-8")


def write_demo(path: str, seed: int = 7, style: str = "chase") -> List[Planted]:
    rows, truth = generate(seed=seed)
    with open(path, "wb") as fh:
        fh.write(render_csv(rows, style))
    return truth
