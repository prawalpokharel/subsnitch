"""Read bank and card statement CSVs into a plain list of transactions.

Everything here is local file parsing. Nothing is sent anywhere.
"""

from __future__ import annotations

import codecs
import csv
import itertools
import os
import re
import unicodedata
from collections import Counter, deque
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Dict, List, NamedTuple, Optional, Sequence, Tuple

from . import merchants


class SubsnitchError(Exception):
    """A problem we can explain to the user in plain English."""


class Txn(NamedTuple):
    date: date
    desc: str
    amount: float  # positive = money leaving the account
    source: str = ""
    line: int = 0
    account: str = ""  # set when several files are read: files that belong to one account share it


@dataclass
class ReadOptions:
    preset: Optional[str] = None
    date_col: Optional[str] = None
    desc_col: Optional[str] = None
    amount_col: Optional[str] = None
    debit_col: Optional[str] = None
    credit_col: Optional[str] = None
    spend_sign: Optional[str] = None  # "positive" | "negative"
    dayfirst: bool = False


@dataclass
class FileInfo:
    path: str
    layout: str = "auto-detected"
    columns: Dict[str, str] = field(default_factory=dict)
    rows: int = 0
    skipped: int = 0
    notes: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    spend_sign: Optional[str] = None  # how purchases are written in the amount column
    sign_guessed: bool = False  # True when subsnitch had to work the sign out from the rows
    currency: Optional[str] = None  # symbol or code found in the amount column
    sign_why: str = ""  # what the sign guess was based on
    skipped_why: Dict[str, int] = field(default_factory=dict)  # reason -> rows left out
    cut_lines: int = 0  # over-long lines that were cut short


# --------------------------------------------------------------------------
# Presets for common US exports
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Layout:
    label: str
    signature: Tuple[str, ...]  # headers that identify this export
    date: str
    desc: str
    amount: Optional[str] = None
    debit: Optional[str] = None
    credit: Optional[str] = None
    spend: Optional[str] = None  # sign of a purchase in the amount column


# Where each layout comes from, and how sure we are of it, is in docs/bank-layouts.md.
# The Bank of America layouts leave the sign to be worked out from the rows.
PRESETS: Dict[str, Tuple[str, List[Layout]]] = {
    "chase": (
        "Chase",
        [
            Layout("Chase card", ("transaction date", "post date", "memo"),
                   "transaction date", "description", amount="amount", spend="negative"),
            Layout("Chase checking", ("details", "posting date", "check or slip #"),
                   "posting date", "description", amount="amount", spend="negative"),
        ],
    ),
    "amex": (
        "American Express",
        [
            Layout("American Express", ("date", "description", "card member", "amount"),
                   "date", "description", amount="amount", spend="positive"),
            Layout("American Express", ("date", "description", "appears on your statement as", "amount"),
                   "date", "description", amount="amount", spend="positive"),
            Layout("American Express", ("date", "description", "amount"),
                   "date", "description", amount="amount", spend="positive"),
        ],
    ),
    "apple": (
        "Apple Card",
        [
            Layout("Apple Card", ("transaction date", "clearing date", "merchant", "amount (usd)"),
                   "transaction date", "merchant", amount="amount (usd)", spend="positive"),
        ],
    ),
    "capitalone": (
        "Capital One",
        [
            Layout("Capital One card", ("transaction date", "posted date", "card no.", "debit", "credit"),
                   "transaction date", "description", debit="debit", credit="credit"),
            Layout("Capital One 360", ("transaction description", "transaction date", "transaction type",
                                       "transaction amount"),
                   "transaction date", "transaction description", amount="transaction amount"),
        ],
    ),
    "citi": (
        "Citi",
        [
            Layout("Citi card", ("status", "date", "description", "debit", "credit"),
                   "date", "description", debit="debit", credit="credit"),
        ],
    ),
    "bofa": (
        "Bank of America",
        [
            Layout("Bank of America card", ("posted date", "reference number", "payee", "amount"),
                   "posted date", "payee", amount="amount"),
            Layout("Bank of America checking", ("date", "description", "amount", "running bal."),
                   "date", "description", amount="amount"),
        ],
    ),
}

# The plain three-column American Express export looks like any generic CSV,
# so it is only used when the user asks for --preset amex.
_AUTO_SKIP = {("date", "description", "amount")}


# --------------------------------------------------------------------------
# Header vocabulary for auto-detection (most specific first)
# --------------------------------------------------------------------------

DATE_NAMES = [
    "transaction date", "trans date", "trans. date", "date of transaction", "purchase date",
    "date", "booking date", "posting date", "posted date", "post date", "effective date",
    "clearing date", "value date", "datum", "buchungstag", "fecha",
]
DESC_NAMES = [
    "description", "transaction description", "original description", "merchant", "payee",
    "name", "merchant name", "details", "memo", "narrative", "particulars", "transaction",
    "verwendungszweck", "beschreibung", "concepto",
]
AMOUNT_NAMES = [
    "amount", "amount (usd)", "transaction amount", "amt", "billing amount", "value",
    "betrag", "importe", "montant",
]
DEBIT_NAMES = [
    "debit", "debits", "debit amount", "withdrawal", "withdrawals", "withdrawal amount",
    "money out", "paid out", "charge", "charges",
]
CREDIT_NAMES = [
    "credit", "credits", "credit amount", "deposit", "deposits", "deposit amount",
    "money in", "paid in",
]
TYPE_NAMES = ["type", "transaction type", "debit/credit", "dr/cr", "credit debit indicator", "details"]
_OTHER_HEADER_WORDS = {"category", "balance", "status", "account", "currency", "check number", "card no."}

_DEBIT_WORDS = {"debit", "dr", "sale", "purchase", "withdrawal", "charge"}
_CREDIT_WORDS = {"credit", "cr", "payment", "deposit", "refund", "return"}

MAX_CELL = 400  # longer cells are cut: nothing a statement needs is that long
MAX_LINE = 50_000
SAMPLE_ROWS = 4000  # rows looked at to work out the layout; the rest is streamed

# --------------------------------------------------------------------------
# Rows that are never a subscription or a bill
#
# Words such as AUTOPAY, THANK YOU or ONLINE PAYMENT say how something was paid,
# not what it was, so a row is only set aside when the whole description is
# clearly the card's own payment, a move between the user's own accounts, cash,
# a bank fee or income. When in doubt the row is kept.
# --------------------------------------------------------------------------

INCOMING_RE = re.compile(
    r"PAYROLL|DIRECT DEP|\bDIR DEP\b|\b(MOBILE|ATM|CHECK|REMOTE|CASH) DEPOSIT\b|^DEPOSIT\b|\bREFUND\b|"
    r"INTEREST (PAID|EARNED|PAYMENT)|CASH ?BACK (BONUS|REDEMPTION|CREDIT)|STATEMENT CREDIT|\bSALARY\b|"
    r"TRANSFER FROM|\bREVERSAL\b|SOC(IAL)? SEC|\bSSA\b|TREAS 310|TAX REF|UNEMPLOYMENT|\bPENSION\b|"
    r"\bANNUITY\b|\bDIVIDEND\b|\bPAYOUT\b|\bCASHOUT\b|\bEARNINGS\b|\b(DASHER|DRIVER|SHOPPER) PAY\b|EDI PAYMNT",
    re.I,
)
_FEES_RE = re.compile(
    r"INTEREST CHARGE|LATE FEE|FOREIGN TRANSACTION FEE|OVERDRAFT|BALANCE FORWARD|BEGINNING BALANCE|ENDING BALANCE",
    re.I,
)
_OWN_TRANSFER_RE = re.compile(
    r"\b(TRANSFER|XFER|TFR)\b.*\b(SAV|SAVINGS|CHK|CHECKING|ACCT|ACCOUNT|MMA|BROKERAGE|IRA)\b|"
    r"\b(TRANSFER|XFER|TFR)\b.*(\.{2,}|X{2,}|#)\s*\d{2,}|"
    r"^(ONLINE |INTERNAL |FUNDS |ACCOUNT |MOBILE )*(TRANSFER|XFER)$",
    re.I,
)
_CASH_RE = re.compile(
    r"\bATM (WITHDRAWAL|W/D|WD|CASH|FEE|DEBIT|TRANSACTION|SURCHARGE)|\bATM$|^ATM #?\d|NON-?[A-Z]* ATM\b|"
    r"CASH ADVANCE|CASH WITHDRAWAL", re.I)
_PAYMENT_WORDS = {"PAYMENT", "PAYMENTS", "AUTOPAY", "EPAY", "EPAYMENT", "PMT", "PYMT"}
_PAYMENT_ONLY_WORDS = _PAYMENT_WORDS | {
    "AUTOMATIC", "AUTO", "ONLINE", "MOBILE", "WEB", "RECEIVED", "THANK", "YOU", "THANKYOU", "ELECTRONIC",
    "INTERNET", "CARD", "CARDS", "CREDIT", "CRD", "E", "ACH", "BANK", "BANKING", "THE", "TO", "FROM", "OF", "ID",
    "PPD", "CHASE", "CITI", "CITIBANK", "AMEX", "AMERICAN", "EXPRESS", "DISCOVER", "CAPITAL", "ONE", "BARCLAYS",
    "BARCLAYCARD", "AMERICA", "BOFA", "WELLS", "FARGO", "SYNCHRONY", "APPLECARD", "GSBANK", "GS", "USAA", "US",
    "CARDMEMBER", "SERV", "SERVICES", "SVC",
}
# Payments to a person, landlord or business through a payment app or wire. Kept, and listed as bills.
P2P_RE = re.compile(
    r"\bZELLE\b|\bVENMO\b|CASH ?APP\b|\bWIRE (TRANSFER|TO|OUT|PAYMENT|FROM)\b|\b(OUTGOING|INCOMING|DOMESTIC) WIRE\b|"
    r"FEDWIRE", re.I)


def is_own_card_payment(desc: str) -> bool:
    """'AUTOMATIC PAYMENT - THANK YOU' is. 'PLANET FITNESS AUTOPAY' names a merchant, so it is not."""
    words = re.findall(r"\b[A-Z]+\b", desc.upper())  # reference codes such as W9041 are not words
    return bool(words) and any(w in _PAYMENT_WORDS for w in words) and all(w in _PAYMENT_ONLY_WORDS for w in words)


def is_non_spend(desc: str) -> bool:
    """True for rows that can never be a subscription or bill."""
    if P2P_RE.search(desc):
        if re.search(r"\bFROM\b|\bINCOMING\b", desc, re.I):
            return True
        if not re.search(r"\bWIRE\b", desc, re.I):
            return False
    return bool(
        is_own_card_payment(desc) or _OWN_TRANSFER_RE.search(desc) or _CASH_RE.search(desc)
        or _FEES_RE.search(desc) or INCOMING_RE.search(desc)
    )


def _norm_header(cell: str) -> str:
    return re.sub(r"\s+", " ", (cell or "").strip().strip('"').lower())


# --------------------------------------------------------------------------
# Low-level value parsing
# --------------------------------------------------------------------------

_CONTROL_RE = re.compile(
    "\x1b\\[[0-9;?]*[A-Za-z]|\x1b\\][^\x07\x1b]*\x07?|"
    "[\x00-\x08\x0b-\x1f\x7f-\x9f​-‏‪-‮⁦-⁩﻿]"
)
_LONG_DIGITS_RE = re.compile(r"\d(?:[ -]?\d){11,}")
HIDDEN_NUMBER = "XXXX"


def clean_cell(cell: str) -> str:
    """Cut over-long cells and drop terminal escape codes and other control characters."""
    if len(cell) > MAX_CELL:
        cell = cell[:MAX_CELL]
    if not cell.isascii() or "\x1b" in cell or not cell.isprintable():
        cell = _CONTROL_RE.sub("", cell)
    return cell.strip()


def mask_numbers(desc: str) -> str:
    """Hide card and account numbers (runs of 12 or more digits) wherever a description is shown."""
    return _LONG_DIGITS_RE.sub(HIDDEN_NUMBER, desc) if any(c.isdigit() for c in desc) else desc


_CR_DR_RE = re.compile(r"(?<=[\d )])\s?(CR|DR)$", re.I)
_SIGN_CHARS = "-−‒–+"
_NUMBER_CHARS = set("0123456789.,'   ")


def _split_amount(value: str) -> Optional[Tuple[bool, str, str]]:
    """Split an amount cell into (is negative, bare number text, currency text)."""
    s = value.strip()
    if not s or len(s) > 40:
        return None
    negative = False
    if s[0] == "(" and s[-1] == ")":
        negative, s = True, s[1:-1].strip()
    m = _CR_DR_RE.search(s)
    if m:
        if m.group(1).upper() == "CR":
            negative = not negative
        s = s[: m.start()].strip()
    currency = []
    # peel signs, currency symbols and short currency codes off both ends
    for _ in range(6):
        if not s:
            return None
        head, tail = s[0], s[-1]
        if head in _SIGN_CHARS:
            negative, s = (not negative if head != "+" else negative), s[1:].lstrip()
        elif tail in "-−‒–":
            negative, s = not negative, s[:-1].rstrip()
        elif unicodedata.category(head) == "Sc":
            currency.append(head)
            s = s[1:].lstrip()
        elif unicodedata.category(tail) == "Sc":
            currency.append(tail)
            s = s[:-1].rstrip()
        elif head.isalpha():
            n = next((i for i, c in enumerate(s) if not (c.isalpha() or c == ".")), len(s))
            if n > 4:
                return None
            currency.insert(0, s[:n].rstrip("."))
            s = s[n:].lstrip()
        elif tail.isalpha():
            n = next((i for i, c in enumerate(reversed(s)) if not c.isalpha()), len(s))
            if n > 4:
                return None
            currency.append(s[len(s) - n:])
            s = s[: len(s) - n].rstrip()
        else:
            break
    if not s or not s[0].isdigit() or not set(s) <= _NUMBER_CHARS:
        return None
    return negative, s, "".join(currency)


def parse_amount(value: str, decimal: Optional[str] = None) -> Optional[float]:
    """Turn '$1,234.56', '(12.34)', '12,34', 'CHF 1'234.50' or '5.00 CR' into a float.

    `decimal` is the decimal mark the column uses ('.' or ','), when that is known.
    """
    if value is None:
        return None
    parts = _split_amount(value)
    if parts is None:
        return None
    negative, s, _ = parts
    for ch in " '  ":
        if ch in s:
            s = s.replace(ch, "")
    dots, commas = s.count("."), s.count(",")
    if dots and commas:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif dots or commas:
        mark = "." if dots else ","
        groups = s.split(mark)
        if len(groups) > 2:
            if any(len(g) != 3 for g in groups[1:]):
                return None  # 01.02.2026 is a date, not a number
            s = "".join(groups)
        else:
            tail = len(groups[1])
            # 0.649 and 1234.567 cannot be thousands: a leading group is 1 to 3 digits and never starts with 0
            can_group = tail == 3 and 1 <= len(groups[0]) <= 3 and not groups[0].startswith("0")
            if decimal == mark:
                thousands = False
            elif decimal:
                thousands = can_group
            else:
                thousands = can_group and mark == ","
            s = "".join(groups) if thousands else groups[0] + "." + groups[1]
    try:
        number = float(s)
    except ValueError:
        return None
    return -number if negative else number


def decimal_convention(values: Sequence[str]) -> Optional[str]:
    """Work out a column's decimal mark from all its values, so '1.234' is read the way the file means."""
    dot = comma = dot3 = comma3 = 0
    for v in values:
        parts = _split_amount(v) if v else None
        if not parts:
            continue
        s = parts[1]
        for mark in ".,":
            i = s.rfind(mark)
            if i < 0:
                continue
            tail = len(s) - i - 1
            other = "," if mark == "." else "."
            lead = s[:i]
            if 1 <= tail <= 2 or (other in lead) or (tail == 3 and (lead.startswith("0") or len(lead) > 3)):
                dot, comma = (dot + 1, comma) if mark == "." else (dot, comma + 1)
            elif tail == 3 and other not in s:
                dot3, comma3 = (dot3 + 1, comma3) if mark == "." else (dot3, comma3 + 1)
    if dot > comma:
        return "."
    if comma > dot:
        return ","
    if dot3 and not comma3:
        return ","  # only ever 1.234: the dot groups thousands
    if comma3 and not dot3:
        return "."
    return None


def column_currency(values: Sequence[str]) -> Optional[str]:
    """The currency symbol or code most amount cells carry, if most of them carry one."""
    seen: Counter = Counter()
    total = 0
    for v in values:
        parts = _split_amount(v) if v else None
        if parts:
            total += 1
            if parts[2]:
                seen[parts[2]] += 1
    if not seen:
        return None
    cur, n = seen.most_common(1)[0]
    return cur if n >= 0.5 * total else None


_DATE_FORMATS_MDY = [
    "%m/%d/%Y", "%m/%d/%y", "%d/%m/%Y", "%d/%m/%y", "%Y-%m-%d", "%Y/%m/%d",
    "%m-%d-%Y", "%d-%m-%Y", "%m-%d-%y", "%d-%m-%y", "%d.%m.%Y", "%d.%m.%y", "%Y%m%d",
    "%b %d, %Y", "%B %d, %Y", "%d %b %Y", "%d %B %Y", "%d-%b-%Y", "%d-%b-%y", "%b %d %Y",
    "%Y.%m.%d",
]
_AMBIGUOUS = {"%m/%d/%Y": "%d/%m/%Y", "%m/%d/%y": "%d/%m/%y", "%m-%d-%Y": "%d-%m-%Y", "%m-%d-%y": "%d-%m-%y"}
_TIME_TAIL = re.compile(r"[T ]+\d{1,2}:\d{2}")


def _clean_date(value: str) -> str:
    s = (value or "").strip().strip('"')[:40]
    m = _TIME_TAIL.search(s)
    if m and m.start() > 0 and s[m.start() - 1].isdigit():
        s = s[: m.start()]
    return s.strip()


def _try_date(value: str, fmt: str) -> Optional[date]:
    try:
        d = datetime.strptime(value, fmt).date()
    except ValueError:
        return None
    if fmt == "%Y%m%d" and len(value) != 8:
        return None
    if 1990 <= d.year <= 2100:
        return d
    return None


def _disorder(values: Sequence[str], fmt: str) -> int:
    """How many neighbouring rows break the file's date order (0 = perfectly sorted)."""
    dates = [d for d in (_try_date(v, fmt) for v in values) if d]
    up = sum(1 for a, b in zip(dates, dates[1:]) if b > a)
    down = sum(1 for a, b in zip(dates, dates[1:]) if b < a)
    return min(up, down)


def _format_order(dayfirst: bool) -> List[str]:
    if not dayfirst:
        return list(_DATE_FORMATS_MDY)
    order = list(_DATE_FORMATS_MDY)
    for us, eu in _AMBIGUOUS.items():
        i, j = order.index(us), order.index(eu)
        order[i], order[j] = order[j], order[i]
    return order


def detect_date_format(values: Sequence[str], dayfirst: bool = False) -> Tuple[Optional[str], float]:
    """Pick the date format that parses the most values. Returns (format, share parsed)."""
    sample = [_clean_date(v) for v in values if (v or "").strip()][:400]
    if not sample:
        return None, 0.0
    best, best_hits = None, 0
    for fmt in _format_order(dayfirst):
        hits = sum(1 for v in sample if _try_date(v, fmt))
        if hits > best_hits:
            best, best_hits = fmt, hits
    return best, best_hits / len(sample)


def parse_date(value: str, fmt: Optional[str], dayfirst: bool = False) -> Optional[date]:
    s = _clean_date(value)
    if not s:
        return None
    if fmt:
        d = _try_date(s, fmt)
        if d:
            return d
    for other in _format_order(dayfirst):
        d = _try_date(s, other)
        if d:
            return d
    return None


# --------------------------------------------------------------------------
# File-level reading
# --------------------------------------------------------------------------


def _pick_encoding(head: bytes, path: str) -> str:
    name = os.path.basename(path)
    if head[:4] == b"PK\x03\x04" or head[:4] == b"\xd0\xcf\x11\xe0":
        raise SubsnitchError(
            f"{name} looks like an Excel workbook, not a CSV.\n"
            "  Open it in Excel or Numbers, choose File > Save As (or Export) > CSV, and try again."
        )
    if head[:4] == b"%PDF":
        raise SubsnitchError(
            f"{name} is a PDF statement. subsnitch reads CSV exports.\n"
            "  On your bank's website look for Download or Export transactions and pick CSV."
        )
    start = head[:200].lstrip().upper()
    if start.startswith(b"OFXHEADER") or start.startswith(b"<OFX") or start.startswith(b"!TYPE:"):
        raise SubsnitchError(
            f"{name} is a Quicken/OFX file. subsnitch reads CSV exports.\n"
            "  Download the same transactions again and pick CSV (sometimes called Spreadsheet or Excel CSV)."
        )
    if head.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig"
    if head.startswith(b"\xff\xfe") or head.startswith(b"\xfe\xff"):
        return "utf-16"
    if head[:2000].count(b"\x00") > 20:
        return "utf-16-le" if head[1:2] == b"\x00" else "utf-16-be"
    try:
        codecs.getincrementaldecoder("utf-8")().decode(head, final=False)
        return "utf-8"
    except UnicodeDecodeError:
        return "cp1252"


class _Records:
    """Yield one complete CSV record at a time, however large the file is.

    A quoted cell may run over a few lines. A quotation mark that never closes
    would otherwise swallow the rest of the file, so after a few lines the line
    is read without its quotes and counted.
    """

    MAX_SPAN = 8

    def __init__(self, lines):
        self._lines = lines
        self._pending: deque = deque()
        self.line_no = 0  # line the latest record started on
        self._next_line = 0
        self.unclosed: List[int] = []
        self.cut = 0

    def _take(self) -> Optional[Tuple[int, str]]:
        if self._pending:
            return self._pending.popleft()
        for line in self._lines:
            self._next_line += 1
            if len(line) > MAX_LINE:
                line = line[:MAX_LINE] + "\n"
                self.cut += 1
            if "\x00" in line:
                line = line.replace("\x00", "")  # the csv module on Python before 3.11 refuses NUL bytes
            return self._next_line, line
        return None

    def __iter__(self):
        while True:
            first = self._take()
            if first is None:
                return
            number, text = first
            if text.count('"') % 2 == 0:
                self.line_no = number
                yield text
                continue
            held = [first]
            closed = False
            while len(held) < self.MAX_SPAN:
                more = self._take()
                if more is None:
                    break
                held.append(more)
                if sum(t.count('"') for _, t in held) % 2 == 0:
                    closed = True
                    break
            if closed:
                self.line_no = number
                yield "".join(t for _, t in held)
            else:
                self.unclosed.append(number)
                self.line_no = number
                self._pending.extendleft(reversed(held[1:]))
                yield text.replace('"', "")


def _sniff_delimiter(lines: Sequence[str]) -> str:
    lines = [ln for ln in lines if ln.strip()][:40]
    best, best_score = ",", 0
    for delim in (",", ";", "\t", "|"):
        counts: Counter = Counter()
        try:
            for row in csv.reader(lines, delimiter=delim):
                if len(row) > 1:
                    counts[len(row)] += 1
        except csv.Error:
            continue
        if not counts:
            continue
        width, rows = counts.most_common(1)[0]
        score = rows * 100 + width
        if score > best_score:
            best, best_score = delim, score
    return best


_HEADER_WORDS = set(DATE_NAMES + DESC_NAMES + AMOUNT_NAMES + DEBIT_NAMES + CREDIT_NAMES + TYPE_NAMES) | _OTHER_HEADER_WORDS


def _is_header_row(row: Sequence[str]) -> bool:
    hits = 0
    for cell in row:
        c = _norm_header(cell)
        if not c or len(c) > 40 or re.search(r"\d{2}", c):
            continue
        if c in _HEADER_WORDS or "date" in c or "amount" in c or "descri" in c:
            hits += 1
    return hits >= 2


def _find_col(headers: List[str], names: Sequence[str], fuzzy: Sequence[str] = ()) -> Optional[int]:
    for name in names:
        if name in headers:
            return headers.index(name)
    for token in fuzzy:
        for i, h in enumerate(headers):
            if token in h:
                return i
    return None


def _resolve_override(spec: str, headers: List[str], shown: List[str], what: str, path: str) -> int:
    s = spec.strip()
    if s.isdigit():
        i = int(s) - 1
        if 0 <= i < len(headers):
            return i
    low = _norm_header(s)
    if low in headers:
        return headers.index(low)
    partial = [i for i, h in enumerate(headers) if low and low in h]
    if len(partial) == 1:
        return partial[0]
    cols = ", ".join(f"{i + 1}={c!r}" for i, c in enumerate(shown))
    raise SubsnitchError(
        f"I could not find a {what} column called {spec!r} in {os.path.basename(path)}.\n"
        f"  The columns in that file are: {cols}\n"
        "  Use the exact name, or its number (for example --date-col 1)."
    )


def _column_values(rows: List[List[str]], i: int) -> List[str]:
    return [r[i] for r in rows if i < len(r)]


def _infer_by_content(rows: List[List[str]], width: int, dayfirst: bool):
    """Guess date, description and amount columns from what the cells look like."""
    date_scores, amount_scores, text_scores = {}, {}, {}
    for i in range(width):
        vals = [v for v in _column_values(rows[:1200], i) if v.strip()]
        if not vals:
            continue
        sample = vals[:300]
        _, share = detect_date_format(sample[:80], dayfirst)
        date_scores[i] = share
        ok = sum(1 for v in sample if parse_amount(v) is not None)
        decimals = sum(1 for v in sample if re.search(r"[.,]\d{2}\D{0,4}$", v))
        long_ints = sum(1 for v in sample if re.fullmatch(r"\d{6,}", v))
        amount_scores[i] = (ok / len(sample)) * (0.4 + 0.6 * decimals / len(sample)) - long_ints / len(sample)
        alpha = sum(1 for v in sample if re.search(r"[A-Za-z]{3}", v))
        avg_len = sum(len(v) for v in sample) / len(sample)
        distinct = len(set(sample)) / len(sample)
        text_scores[i] = (alpha / len(sample)) * min(avg_len, 40) * (0.3 + distinct)
    return date_scores, amount_scores, text_scores


_NOT_A_SHOP_RE = re.compile(r"\bUBER\b|\bLYFT\b|DOORDASH|INSTACART|\bDRIVER\b|\bPAYMENT\b", re.I)


def _is_purchase_row(desc: str) -> bool:
    """A row at a subscription service or an everyday shop: almost certainly money going out."""
    if is_non_spend(desc) or _NOT_A_SHOP_RE.search(desc):
        return False
    known = merchants.lookup(desc)
    return (known is not None and not known.bill) or merchants.is_everyday(desc)


def _spend_sign_from_rows(pairs: Sequence[Tuple[str, float]]) -> Tuple[str, str]:
    """Work out whether purchases are stored as positive or negative numbers.

    Evidence, strongest first: rows at shops and subscription services are purchases
    and rows of pay or benefits are income, then the sign most rows have.
    """
    pos = sum(1 for _, a in pairs if a > 0)
    neg = sum(1 for _, a in pairs if a < 0)
    if neg == 0:
        return "positive", "all amounts are positive"
    if pos == 0:
        return "negative", "all amounts are negative"
    shop_pos = sum(1 for d, a in pairs if a > 0 and _is_purchase_row(d))
    shop_neg = sum(1 for d, a in pairs if a < 0 and _is_purchase_row(d))
    in_pos = sum(1 for d, a in pairs if a > 0 and INCOMING_RE.search(d))
    in_neg = sum(1 for d, a in pairs if a < 0 and INCOMING_RE.search(d))
    # purchases on one sign and income on the other is the clearest picture there is
    for_negative = shop_neg + in_pos
    for_positive = shop_pos + in_neg
    if for_negative + for_positive >= 5 and max(for_negative, for_positive) >= 4 * min(for_negative, for_positive):
        if for_negative > for_positive:
            return "negative", "rows at shops and subscription services are negative"
        return "positive", "rows at shops and subscription services are positive"
    if max(pos, neg) >= 2 * min(pos, neg):
        return ("negative", "most rows are negative") if neg > pos else ("positive", "most rows are positive")
    return ("negative", "slightly more rows are negative") if neg > pos else ("positive", "slightly more rows are positive")


def load_statement(path: str, opts: Optional[ReadOptions] = None) -> Tuple[List[Txn], FileInfo]:
    opts = opts or ReadOptions()
    name = os.path.basename(path)
    info = FileInfo(path=path)
    if not os.path.exists(path):
        raise SubsnitchError(
            f"I can't find a file called {path!r}.\n"
            "  Tip: drag the CSV file from Finder or Explorer into this window to paste its full path."
        )
    if os.path.isdir(path):
        raise SubsnitchError(f"{path!r} is a folder with no CSV files in it.")
    try:
        with open(path, "rb") as fh:
            head = fh.read(1 << 20)
    except OSError as exc:
        raise SubsnitchError(f"I couldn't open {name}: {exc.strerror or exc}.") from exc
    if not head.strip():
        raise SubsnitchError(f"{name} is empty. Download the statement again and pick the CSV format.")
    encoding = _pick_encoding(head, path)
    old_limit = csv.field_size_limit()
    csv.field_size_limit(MAX_LINE * (_Records.MAX_SPAN + 1))
    try:
        with open(path, "r", encoding=encoding, errors="replace", newline="") as fh:
            return _read_stream(fh, path, name, info, opts)
    except csv.Error as exc:
        raise SubsnitchError(
            f"{name} is not laid out like a CSV file I can read ({exc}).\n"
            "  Download the statement again and pick the CSV format."
        ) from exc
    finally:
        csv.field_size_limit(old_limit)


def _read_stream(fh, path: str, name: str, info: FileInfo, opts: ReadOptions) -> Tuple[List[Txn], FileInfo]:
    records = _Records(fh)
    stream = iter(records)
    first_lines = list(itertools.islice(stream, 60))
    delim = _sniff_delimiter(first_lines)
    reader = csv.reader(itertools.chain(first_lines, stream), delimiter=delim)

    def rows():
        # csv.reader pulls exactly one record per row, so the record's line number is current
        seen = 0
        for row in reader:
            seen += 1
            if not any(row):
                continue
            yield (seen if seen <= len(first_lines) else records.line_no), [clean_cell(c) for c in row]

    numbered = rows()
    sample = list(itertools.islice(numbered, SAMPLE_ROWS))
    sample = [(n, r) for n, r in sample if any(r)]
    if not sample:
        raise SubsnitchError(f"{name} has no rows I can read.")
    header_at = None
    for i, (_, row) in enumerate(sample[:40]):
        if _is_header_row(row):
            header_at = i
            break
    if header_at is None and len(sample) > 2:
        # unfamiliar column names: a first row of plain words above rows of dates and numbers
        def _valueish(cell: str) -> bool:
            return parse_amount(cell) is not None or detect_date_format([cell], opts.dayfirst)[1] == 1.0

        first = sample[0][1]
        if len(first) > 1 and all(c and not _valueish(c) for c in first) and \
                sum(1 for c in sample[1][1] if _valueish(c)) >= 2 and len(set(first)) == len(first):
            header_at = 0
    if header_at is None:
        width = Counter(len(r) for _, r in sample).most_common(1)[0][0]
        shown = [f"column {i + 1}" for i in range(width)]
        headers = list(shown)
        info.notes.append("no header row, columns guessed from their contents")
    else:
        shown = [c or f"column {i + 1}" for i, c in enumerate(sample[header_at][1])]
        headers = [_norm_header(c) for c in shown]
        sample = sample[header_at + 1:]
    width = len(headers)
    rows_only = [r for _, r in sample]

    date_i = desc_i = amount_i = debit_i = credit_i = type_i = None
    spend = opts.spend_sign
    layout_label = None

    # 1. presets
    if opts.preset:
        key = opts.preset.lower().replace(" ", "").replace("-", "").replace("_", "")
        aliases = {"americanexpress": "amex", "applecard": "apple", "capone": "capitalone",
                   "bankofamerica": "bofa", "boa": "bofa", "citibank": "citi"}
        key = aliases.get(key, key)
        if key not in PRESETS:
            raise SubsnitchError(
                f"I don't know a preset called {opts.preset!r}. Available presets: {', '.join(PRESETS)}.\n"
                "  You can also leave --preset out and let subsnitch detect the columns."
            )
        candidates = [lay for lay in PRESETS[key][1] if all(h in headers for h in lay.signature)]
        if not candidates:
            raise SubsnitchError(
                f"{name} doesn't look like a {PRESETS[key][0]} export (its columns are: {', '.join(shown)}).\n"
                "  Try again without --preset and subsnitch will detect the columns itself."
            )
        chosen = candidates[0]
    else:
        chosen = None
        for _, layouts in PRESETS.values():
            for lay in layouts:
                if lay.signature in _AUTO_SKIP:
                    continue
                if all(h in headers for h in lay.signature):
                    chosen = lay
                    break
            if chosen:
                break
    if chosen:
        layout_label = chosen.label
        date_i = headers.index(chosen.date) if chosen.date in headers else None
        desc_i = headers.index(chosen.desc) if chosen.desc in headers else None
        if chosen.amount and chosen.amount in headers:
            amount_i = headers.index(chosen.amount)
        if chosen.debit and chosen.debit in headers and chosen.credit in headers:
            debit_i, credit_i = headers.index(chosen.debit), headers.index(chosen.credit)
        spend = spend or chosen.spend

    # 2. header names
    if header_at is not None:
        if date_i is None:
            date_i = _find_col(headers, DATE_NAMES, ("date",))
        if desc_i is None:
            desc_i = _find_col(headers, DESC_NAMES, ("descri", "merchant", "payee"))
        if amount_i is None and debit_i is None:
            amount_i = _find_col(headers, AMOUNT_NAMES, ("amount",))
            d = _find_col(headers, DEBIT_NAMES)
            c = _find_col(headers, CREDIT_NAMES)
            if amount_i is None and d is not None and c is not None:
                debit_i, credit_i = d, c
            elif amount_i is None and d is not None:
                amount_i, spend = d, spend or "positive"
        type_i = _find_col(headers, TYPE_NAMES)

    # 3. explicit overrides win
    if opts.date_col:
        date_i = _resolve_override(opts.date_col, headers, shown, "date", path)
    if opts.desc_col:
        desc_i = _resolve_override(opts.desc_col, headers, shown, "description", path)
    if opts.amount_col:
        amount_i = _resolve_override(opts.amount_col, headers, shown, "amount", path)
        debit_i = credit_i = None
    if opts.debit_col and opts.credit_col:
        debit_i = _resolve_override(opts.debit_col, headers, shown, "debit", path)
        credit_i = _resolve_override(opts.credit_col, headers, shown, "credit", path)
        amount_i = None

    # 4. check the picks against the cell contents, guess what is still missing
    date_scores, amount_scores, text_scores = _infer_by_content(rows_only, width, opts.dayfirst)
    if date_i is not None and not opts.date_col and date_scores.get(date_i, 0) < 0.6:
        date_i = None
    if amount_i is not None and not opts.amount_col:
        vals = [v for v in _column_values(rows_only, amount_i) if v][:300]
        if not vals or sum(1 for v in vals if parse_amount(v) is not None) / len(vals) < 0.6:
            amount_i = None
    if date_i is None and date_scores:
        cand = max(date_scores, key=lambda i: date_scores[i])
        if date_scores[cand] >= 0.6:
            date_i = cand
    if desc_i is not None and not opts.desc_col and text_scores.get(desc_i, 0) <= 1:
        desc_i = None
    taken = {date_i}
    if amount_i is None and debit_i is None:
        cands = {i: s for i, s in amount_scores.items() if i not in taken and date_scores.get(i, 0) < 0.6}
        if cands:
            cand = max(cands, key=lambda i: cands[i])
            if cands[cand] >= 0.3:
                amount_i = cand
    taken |= {amount_i, debit_i, credit_i}
    if desc_i is None:
        cands = {i: s for i, s in text_scores.items() if i not in taken}
        if cands:
            cand = max(cands, key=lambda i: cands[i])
            if cands[cand] > 1:
                desc_i = cand

    cols = ", ".join(f"{i + 1}={c!r}" for i, c in enumerate(shown))
    missing = []
    if date_i is None:
        missing.append(("date", "--date-col"))
    if desc_i is None:
        missing.append(("description", "--desc-col"))
    if amount_i is None and debit_i is None:
        missing.append(("amount", "--amount-col"))
    if missing:
        what = " and ".join(m[0] for m in missing)
        flags = " ".join(f'{m[1]} "NAME"' for m in missing)
        raise SubsnitchError(
            f"I couldn't tell which column in {name} is the {what}.\n"
            f"  The columns in that file are: {cols}\n"
            f"  Tell me with: subsnitch {name} {flags}   (a column number works too)"
        )

    date_values = _column_values(rows_only, date_i)
    fmt, _ = detect_date_format(date_values, opts.dayfirst)
    other = _AMBIGUOUS.get(fmt or "")
    if other and not opts.dayfirst:
        cleaned = [_clean_date(v) for v in date_values if v]
        if cleaned and all(_try_date(v, other) for v in cleaned):
            # every date works both ways round: rows of a statement are in date order, so
            # prefer the reading that keeps them in order
            mess_us, mess_eu = _disorder(cleaned, fmt), _disorder(cleaned, other)
            if mess_us >= 3 and mess_eu * 5 <= mess_us:
                fmt = other
                info.notes.append("dates read as day/month/year, which keeps the rows in date order")
            elif mess_eu >= 3 and mess_us * 5 <= mess_eu:
                info.notes.append("dates read as month/day/year, which keeps the rows in date order")
            else:
                info.warnings.append(
                    f"The dates in {name} could be month/day or day/month (for example {cleaned[0]}). "
                    "I read them as month/day. If that is wrong, run again with --dayfirst."
                )

    money_cols = [i for i in (amount_i, debit_i, credit_i) if i is not None]
    money_values = [v for i in money_cols for v in _column_values(rows_only, i)]
    decimal = decimal_convention(money_values)
    info.currency = column_currency(money_values)

    # the type column gives the sign when every amount is unsigned and it only says debit or credit
    use_kind = False
    if amount_i is not None and type_i is not None and not spend:
        kinds = {r[type_i].lower() for r in rows_only if type_i < len(r) and r[type_i]}
        amounts = [parse_amount(v, decimal) for v in _column_values(rows_only, amount_i)]
        unsigned = all(a >= 0 for a in amounts if a is not None)
        use_kind = bool(unsigned and kinds and kinds <= (_DEBIT_WORDS | _CREDIT_WORDS) and kinds & _CREDIT_WORDS)
        if use_kind:
            info.notes.append("debit/credit taken from the type column")

    # 5. read the rows, the sample first and then the rest of the file as it streams past
    need = max(i for i in (date_i, desc_i, amount_i, debit_i, credit_i) if i is not None)
    date_cache: Dict[str, Optional[date]] = {}
    desc_cache: Dict[str, str] = {}
    txns: List[Txn] = []
    skipped = 0
    left_out: Counter = Counter()
    for line_no, row in itertools.chain(sample, numbered):
        if need >= len(row):
            skipped += 1
            left_out["too few columns"] += 1
            continue
        raw_date = row[date_i]
        d = date_cache.get(raw_date, False)
        if d is False:
            d = date_cache[raw_date] = parse_date(raw_date, fmt, opts.dayfirst)
        if d is None:
            skipped += 1
            left_out["no date I could read"] += 1
            continue
        if amount_i is not None:
            amt = parse_amount(row[amount_i], decimal)
            if amt is not None and use_kind and row[type_i].lower() in _CREDIT_WORDS:
                amt = -amt
        else:
            deb = parse_amount(row[debit_i], decimal)
            cre = parse_amount(row[credit_i], decimal)
            if deb:
                amt = abs(deb)
            elif cre:
                amt = -abs(cre)
            elif deb == 0 or cre == 0:
                amt = 0.0
            else:
                amt = None
        if amt is None:
            skipped += 1
            left_out["no amount I could read"] += 1
            continue
        raw_desc = row[desc_i]
        desc = desc_cache.get(raw_desc)
        if desc is None:
            desc = desc_cache[raw_desc] = mask_numbers(raw_desc)
        txns.append(Txn(d, desc, round(amt, 2) + 0.0, name, line_no))

    if not txns:
        raise SubsnitchError(
            f"I read {name} but found no rows with both a date and an amount.\n"
            f"  The columns in that file are: {cols}\n"
            "  If I picked the wrong ones, set them with --date-col, --desc-col and --amount-col."
        )

    # 6. sign convention
    if amount_i is not None and not use_kind:
        if not spend:
            spend, why = _spend_sign_from_rows([(t.desc, t.amount) for t in txns[:20000]])
            info.notes.append(f"purchases read as {spend} amounts ({why})")
            info.sign_guessed = True
            info.sign_why = why
        info.spend_sign = spend
        if spend == "negative":
            txns = [t._replace(amount=-t.amount + 0.0) for t in txns]

    if records.unclosed:
        n = len(records.unclosed)
        info.warnings.append(
            f"{name} has a quotation mark that is never closed on line {records.unclosed[0]}"
            + (f" and {n - 1} more line{'s' if n > 2 else ''}" if n > 1 else "")
            + f". I read {'those lines' if n > 1 else 'that line'} without the quotation marks. "
            "Check that the charges from around there look right."
        )
    if records.cut:
        info.notes.append(f"{records.cut} very long line{'s were' if records.cut > 1 else ' was'} cut short")
    info.layout = layout_label or "auto-detected columns"
    info.columns = {"date": shown[date_i], "description": shown[desc_i]}
    if amount_i is not None:
        info.columns["amount"] = shown[amount_i]
    else:
        info.columns["debit"], info.columns["credit"] = shown[debit_i], shown[credit_i]
    info.rows, info.skipped = len(txns), skipped
    info.skipped_why, info.cut_lines = dict(left_out), records.cut
    return txns, info


def _same_account(a: List[Txn], b: List[Txn]) -> bool:
    """Two files are exports of the same account when nearly every row in their shared dates matches.

    Two different cards can share many identical rows (the same subscriptions on the
    same days), so the test is strict: at least 90% of the rows on both sides.
    """
    if not a or not b:
        return False
    lo = max(min(t.date for t in a), min(t.date for t in b))
    hi = min(max(t.date for t in a), max(t.date for t in b))
    if lo > hi:
        return False
    ca = Counter((t.date, t.desc.upper(), t.amount) for t in a if lo <= t.date <= hi)
    cb = Counter((t.date, t.desc.upper(), t.amount) for t in b if lo <= t.date <= hi)
    larger = max(sum(ca.values()), sum(cb.values()))
    matched = sum((ca & cb).values())
    return matched > 0 and matched >= 0.9 * larger


def load_many(paths: Sequence[str], opts: Optional[ReadOptions] = None) -> Tuple[List[Txn], List[FileInfo]]:
    """Load several statements. Rows repeated by overlapping exports of one account count once.

    The same charge on two different accounts is kept: that is two real charges.
    """
    per_file: List[List[Txn]] = []
    infos: List[FileInfo] = []
    for p in paths:
        txns, info = load_statement(p, opts)
        per_file.append(txns)
        infos.append(info)
    return merge_files(per_file, infos), infos


def _span(txns: List[Txn]) -> Tuple[date, date]:
    return min(t.date for t in txns), max(t.date for t in txns)


def _accounts(per_file: List[List[Txn]], same: List[int]) -> List[int]:
    """Work out which files continue one another.

    Exports of one account that overlap are already grouped (`same`). Files whose dates do
    not overlap at all (January to June, then July to December) are taken as one account
    too. Files that cover the same dates with different rows are different accounts, so a
    card whose export ends in August is judged against August, not against another card.
    """
    account = list(same)
    spans: Dict[int, List[Tuple[date, date]]] = {}
    for i, txns in enumerate(per_file):
        if txns:
            spans.setdefault(account[i], []).append(_span(txns))
    for i in sorted(spans):
        if account[i] != i:
            continue
        for j in sorted(spans):
            if j <= i or account[j] != j or j not in spans:
                continue
            if all(a_hi < b_lo or b_hi < a_lo for a_lo, a_hi in spans[i] for b_lo, b_hi in spans[j]):
                spans[i] += spans.pop(j)
                account = [i if a == j else a for a in account]
    return account


def merge_files(per_file: List[List[Txn]], infos: List[FileInfo]) -> List[Txn]:
    merged = _merge_files(per_file, infos)
    merged.sort(key=lambda t: (t.date, t.desc))
    return merged


def _merge_files(per_file: List[List[Txn]], infos: List[FileInfo]) -> List[Txn]:
    group = list(range(len(per_file)))

    def find(i: int) -> int:
        while group[i] != i:
            i = group[i]
        return i

    for i in range(len(per_file)):
        for j in range(i + 1, len(per_file)):
            if find(i) != find(j) and _same_account(per_file[i], per_file[j]):
                group[find(j)] = find(i)
    merged: List[Txn] = []
    dropped = 0
    same = [find(i) for i in range(len(per_file))]
    if len(per_file) > 1:
        account = _accounts(per_file, same)
        if len(set(account)) > 1:
            labels = {a: f"account {n}" for n, a in enumerate(sorted(set(account)), 1)}
            per_file = [[t._replace(account=labels[account[i]]) for t in txns] for i, txns in enumerate(per_file)]
    for root in sorted(set(same)):
        members = [i for i in range(len(per_file)) if same[i] == root]
        if len(members) == 1:
            merged.extend(per_file[members[0]])
            continue
        seen: Counter = Counter()
        for i in members:
            local: Counter = Counter()
            for t in per_file[i]:
                key = (t.date, t.desc.upper(), t.amount)
                local[key] += 1
                if local[key] > seen[key]:
                    merged.append(t)
                else:
                    dropped += 1
            for key, n in local.items():
                if n > seen[key]:
                    seen[key] = n
    if dropped and infos:
        infos[-1].notes.append(
            f"{dropped} rows were in more than one export of the same account and were counted once")
    return merged
