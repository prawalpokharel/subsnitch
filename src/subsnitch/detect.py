"""Find recurring charges in a list of transactions."""

from __future__ import annotations

import re
import statistics
from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from decimal import ROUND_HALF_UP, Decimal
from datetime import date, timedelta
from typing import Dict, List, Optional, Sequence, Tuple

from . import merchants
from .reader import P2P_RE, Txn, is_non_spend, is_own_card_payment


@dataclass(frozen=True)
class Cadence:
    name: str
    days: float
    lo: int
    hi: int
    per_year: int
    min_n: int
    slack: float
    every: str

    @property
    def per(self) -> str:
        """'a month', 'every 2 weeks'."""
        return f"every {self.every}" if self.every[0].isdigit() else f"a {self.every}"


CADENCES = [
    Cadence("weekly", 7.0, 6, 8, 52, 5, 0.5, "week"),
    Cadence("every 2 weeks", 14.0, 13, 15, 26, 4, 0.5, "2 weeks"),
    Cadence("monthly", 30.44, 25, 35, 12, 3, 2.5, "month"),
    Cadence("every 2 months", 60.9, 56, 66, 6, 3, 3.0, "2 months"),
    Cadence("quarterly", 91.3, 84, 98, 4, 3, 3.0, "quarter"),
    Cadence("every 6 months", 182.6, 175, 190, 2, 3, 3.0, "6 months"),
    Cadence("yearly", 365.25, 350, 380, 1, 2, 3.0, "year"),
]
# A charge every 28 days is found as a monthly one first and then told apart by its gaps:
# it comes round thirteen times a year, not twelve.
FOUR_WEEKLY = Cadence("every 4 weeks", 28.0, 27, 29, 13, 4, 0.5, "4 weeks")
SHORT = ("weekly", "every 2 weeks")  # rhythms that are usually habits, not subscriptions

# Words in a merchant's name that say the charge is a plan you signed up for.
PLAN_WORDS_RE = re.compile(
    r"\b(CLUB|PLAN|MEMBER(SHIP)?S?|SUBSCRI\w*|WEEKLY|MONTHLY|ANNUAL|PASS|BOX|CRATE|PREMIUM|PLUS|PRO|"
    r"UNLIMITED|DUES|GYM|FITNESS|YOGA|PILATES|STORAGE|HOSTING|VPN|CLOUD|KITS?|MEALS|MEAL ?PREP)\b"
)

BIG_CHARGE = 300.0  # fixed charges this large (in dollars) are rent, loans or insurance, not subscriptions
# Roughly how many units of a currency make one US dollar, so "large" means the same everywhere.
# Only the order of magnitude matters. A currency that is not listed is treated like the dollar.
UNITS_PER_DOLLAR = {
    "₹": 85, "INR": 85, "RS": 85, "RS.": 85, "¥": 150, "JPY": 150, "円": 150, "CNY": 7, "RMB": 7, "元": 7,
    "KR": 10, "SEK": 10, "NOK": 10, "DKK": 7, "KČ": 23, "CZK": 23, "ZŁ": 4, "PLN": 4, "FT": 360, "HUF": 360,
    "₩": 1350, "KRW": 1350, "₽": 90, "RUB": 90, "₺": 35, "TRY": 35, "R$": 5.5, "BRL": 5.5, "MX$": 18, "MXN": 18,
    "₱": 57, "PHP": 57, "฿": 35, "THB": 35, "RP": 16000, "IDR": 16000, "₫": 25000, "VND": 25000, "R": 18,
    "ZAR": 18, "₦": 1500, "NGN": 1500, "₪": 3.7, "ILS": 3.7, "AED": 3.7, "SAR": 3.75, "HK$": 7.8, "HKD": 7.8,
    "NT$": 32, "TWD": 32, "RM": 4.5, "MYR": 4.5, "₨": 280, "PKR": 280, "৳": 120, "BDT": 120, "E£": 50, "EGP": 50,
    "KSH": 130, "KES": 130, "₴": 41, "UAH": 41, "CLP": 950, "COP": 4100, "ARS": 1000,
}


def big_charge(currency: str) -> float:
    return BIG_CHARGE * UNITS_PER_DOLLAR.get(currency.strip().upper(), 1)


@dataclass
class Flag:
    kind: str  # "price_increase" | "trial_converted" | "duplicate" | "refunded"
    text: str
    yearly_impact: float = 0.0


@dataclass
class Finding:
    name: str
    key: str
    category: str
    cadence: str
    every: str
    amount: float
    yearly: float
    confidence: float
    count: int
    first: date
    last: date
    active: bool
    kind: str = "subscription"  # or "bill", or "habit" (a regular purchase, probably not a subscription)
    merchant: str = ""  # the name without the "($9.99)" added when one merchant has several charges
    refunded: int = 0  # how many of the recent charges were refunded in full
    refunded_amount: float = 0.0  # money given back against the recent charges, part refunds included
    recent: int = 0  # how many recent charges that was out of
    variable: bool = False
    known: bool = False
    cancel_url: Optional[str] = None
    next_expected: Optional[date] = None
    flags: List[Flag] = field(default_factory=list)
    charges: List[Txn] = field(default_factory=list)

    @property
    def monthly(self) -> float:
        return self.yearly / 12.0

    @property
    def confidence_label(self) -> str:
        if self.confidence >= 0.8:
            return "high"
        if self.confidence >= 0.6:
            return "medium"
        return "low"


@dataclass
class Spotted:
    """A known subscription merchant seen too few times to call it recurring."""

    name: str
    category: str
    amount: float
    when: date
    cancel_url: Optional[str] = None


@dataclass
class Result:
    findings: List[Finding]
    spotted: List[Spotted]
    start: Optional[date]
    end: Optional[date]
    transactions: int
    min_confidence: float = 0.5

    def shown(self) -> List[Finding]:
        return [f for f in self.findings if f.confidence >= self.min_confidence]

    def subscriptions(self) -> List[Finding]:
        return [f for f in self.shown() if f.kind == "subscription" and f.active]

    def bills(self) -> List[Finding]:
        return [f for f in self.shown() if f.kind == "bill" and f.active]

    def habits(self) -> List[Finding]:
        return [f for f in self.shown() if f.kind == "habit" and f.active]

    def stopped(self) -> List[Finding]:
        return [f for f in self.shown() if not f.active and f.kind != "habit"]

    @property
    def yearly_total(self) -> float:
        return round(sum(f.yearly for f in self.subscriptions()), 2)

    @property
    def monthly_total(self) -> float:
        # one rule everywhere: the yearly total to the cent, divided by 12, halves rounded up
        cents = (Decimal(str(self.yearly_total)) / 12).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        return float(cents)

    @property
    def bills_yearly_total(self) -> float:
        return round(sum(f.yearly for f in self.bills()), 2)

    @property
    def habits_yearly_total(self) -> float:
        return round(sum(f.yearly for f in self.habits()), 2)

    def flags(self) -> List[Tuple[Finding, Flag]]:
        return [(f, fl) for f in self.shown() if f.active for fl in f.flags]


# --------------------------------------------------------------------------


def _same(a: float, b: float) -> bool:
    return abs(a - b) <= max(0.05, 0.01 * max(a, b))


def _compatible(a: float, b: float, cad: Cadence, loose: bool = False) -> bool:
    if a <= 0 or b <= 0:
        return False
    if loose:
        return 0.3 <= b / a <= 3.3
    if abs(a - b) <= 1.0:
        return True
    ratio = b / a
    if cad.name == "yearly":
        return 0.75 <= ratio <= 1.3
    return 0.6 <= ratio <= 1.6


def _pick(charges: Sequence[Txn], days: Sequence[int], cur: int, taken: set, local: set, lo: int, hi: int,
          cad: Cadence, periods: int, loose: bool = False) -> Optional[int]:
    base = charges[cur]
    best, best_key = None, None
    j = bisect_left(days, days[cur] + lo, cur + 1)
    last = days[cur] + hi
    while j < len(days) and days[j] <= last:
        if j not in taken and j not in local and _compatible(base.amount, charges[j].amount, cad, loose):
            gap = days[j] - days[cur]
            # several charges a month at one merchant are told apart by the day of the month they fall on
            off = abs(charges[j].date.day - base.date.day)
            other_day = cad.days >= 28 and min(off, 31 - off) > 2
            key = (not _same(base.amount, charges[j].amount), other_day, abs(gap - cad.days * periods),
                   abs(charges[j].amount - base.amount))
            if best_key is None or key < best_key:
                best, best_key = j, key
        j += 1
    return best


def _build_chains(charges: Sequence[Txn], cad: Cadence, loose: bool = False) -> List[List[int]]:
    days = [t.date.toordinal() for t in charges]
    taken: set = set()
    chains: List[List[int]] = []
    for i in range(len(charges)):
        if i in taken:
            continue
        chain = [i]
        local = {i}
        skips = 0
        cur = i
        while True:
            nxt = _pick(charges, days, cur, taken, local, cad.lo, cad.hi, cad, 1, loose)
            if nxt is None and len(chain) >= 2 and skips < 1 + len(chain) // 8:
                nxt = _pick(charges, days, cur, taken, local, 2 * cad.lo, 2 * cad.hi, cad, 2, loose)
                if nxt is not None:
                    skips += 1
            if nxt is None:
                break
            chain.append(nxt)
            local.add(nxt)
            cur = nxt
        if len(chain) >= 2:
            chains.append(chain)
            taken |= local
    # two parallel subscriptions can cross over; stitch pieces that continue each other
    if len(chains) > 1:
        chains.sort(key=lambda c: days[c[0]])
        starts = [days[c[0]] for c in chains]
        gone = [False] * len(chains)
        for a in range(len(chains)):
            if gone[a]:
                continue
            grew = True
            while grew:
                grew = False
                end = days[chains[a][-1]]
                b = bisect_left(starts, end + cad.lo)
                while b < len(chains) and starts[b] <= end + cad.hi:
                    if b != a and not gone[b] and _compatible(
                            charges[chains[a][-1]].amount, charges[chains[b][0]].amount, cad, loose):
                        chains[a].extend(chains[b])
                        gone[b] = True
                        grew = True
                        break
                    b += 1
        chains = [c for c, g in zip(chains, gone) if not g]
    return chains


@dataclass
class _Scored:
    idx: List[int]
    cad: Cadence
    reg: float
    stab: float
    cv: float
    variable: bool
    ok: bool
    density: float
    locked: bool = False  # same price on the same day of every month, with no month missed


def _score_chain(charges: Sequence[Txn], idx: List[int], cad: Cadence, known, everyday: bool) -> _Scored:
    items = [charges[i] for i in idx]
    n = len(items)
    gaps = [(b.date - a.date).days for a, b in zip(items, items[1:])]
    devs = []
    for g in gaps:
        k = max(1, round(g / cad.days))
        devs.append(max(0.0, abs(g / k - cad.days) - cad.slack) / ((cad.hi - cad.lo) / 2.0))
    reg = max(0.0, 1.0 - (sum(devs) / len(devs))) if devs else 0.0
    pairs = list(zip(items, items[1:]))
    stab = sum(1 for a, b in pairs if _same(a.amount, b.amount)) / len(pairs) if pairs else 0.0
    amounts = [t.amount for t in items]
    mean = sum(amounts) / n
    cv = (statistics.pstdev(amounts) / mean) if mean > 0 and n > 1 else 0.0
    variable = stab < 0.5
    equal_pairs = sum(1 for a, b in pairs if _same(a.amount, b.amount))
    if known is None and equal_pairs < 2 and cad.name != "yearly":
        variable = True  # one matching pair is not enough to call the price fixed

    med = statistics.median(amounts)
    span = (items[-1].date - items[0].date).days
    similar = sum(
        1 for t in charges
        if items[0].date <= t.date <= items[-1].date and abs(t.amount - med) <= 0.12 * med + 0.05
    ) if len(charges) <= 60 else sum(
        1 for t in charges[min(idx): max(idx) + 1] if abs(t.amount - med) <= 0.12 * med + 0.05
    )
    density = similar / (span / cad.days + 1.0)

    # Three charges before anything is called recurring, well-known merchants included. A yearly
    # charge is the one exception (two): three would need more than two years of statements.
    # Three subscriptions at one merchant look "dense", but each keeps to its own day of the month,
    # which shopping never does.
    locked = False
    if cad.name == "monthly" and n >= 3 and stab == 1.0 and min(gaps) >= 27 and max(gaps) <= 34:
        mid = statistics.median(t.date.day for t in items)
        locked = all(min(abs(t.date.day - mid), 31 - abs(t.date.day - mid)) <= 3 for t in items)
        # only when the crowd around it is the very same price: several plans of one service
        exact = sum(1 for t in charges if items[0].date <= t.date <= items[-1].date and _same(t.amount, med))
        locked = locked and exact == similar
    ok = n >= cad.min_n and (density <= 2.5 or locked)
    if ok and known is None:
        # other same-priced visits in between point to a habit on a different rhythm
        if cad.name in ("yearly", "every 6 months"):
            ok = similar <= n
        elif cad.name == "every 2 months":
            # visits every couple of months (a haircut) look like this too: ask for a longer, cleaner run
            everywhere = sum(1 for t in charges if abs(t.amount - med) <= 0.12 * med + 0.05)
            ok = n >= 4 and n >= 0.75 * everywhere and max(gaps) <= cad.hi
        elif density > 1.3:
            ok = reg >= 0.9 and n >= cad.min_n + 1
    if ok and cad.name in SHORT and known is None:
        # A weekly subscription does not skip weeks and is not one lucky run inside a habit.
        # Shops and restaurants visited weekly are habits whatever the run looks like.
        everywhere = sum(1 for t in charges if abs(t.amount - med) <= 0.12 * med + 0.05)
        ok = not everyday and max(gaps) <= cad.hi and n >= 0.75 * everywhere
    if ok and cad.name in SHORT:
        days = [t.date.weekday() for t in items]
        mode = Counter(days).most_common(1)[0][0]
        near = sum(1 for d in days if min((d - mode) % 7, (mode - d) % 7) <= 1)
        ok = near / n >= 0.75 and not variable
    if ok and variable:
        need = 3 if cad.name == "yearly" else 5
        ok = n >= need and cv <= 0.40 and reg >= 0.8 and not everyday
    if ok and everyday:
        ok = stab >= 0.8 and n >= cad.min_n + 1
    return _Scored(idx, cad, reg, stab, cv, variable, ok, density, locked and ok)


def _noise(charges: Sequence[Txn], idx: List[int], chained: set) -> float:
    first, last = charges[idx[0]].date, charges[idx[-1]].date
    loose = sum(1 for i, t in enumerate(charges) if i not in chained and first <= t.date <= last)
    return loose / (loose + len(idx))


def _analyse_group(charges: List[Txn], known, everyday: bool) -> Tuple[List[_Scored], List[int]]:
    """Return accepted chains (indices into charges) and the indices left over."""
    remaining = list(range(len(charges)))
    accepted: List[_Scored] = []
    for _ in range(4):
        if len(remaining) < 2:
            break
        sub = [charges[i] for i in remaining]
        best: Optional[List[_Scored]] = None
        best_score = 0.0
        for cad, loose in [(c, False) for c in CADENCES] + [(c, True) for c in CADENCES if c.name not in SHORT]:
            scored = [_score_chain(sub, c, cad, known, everyday) for c in _build_chains(sub, cad, loose)]
            good = [s for s in scored if s.ok and (s.variable or not loose)]
            if not good:
                continue
            chained = {i for s in good for i in s.idx}
            kept = []
            for s in good:
                noise = _noise(sub, s.idx, chained)
                limit = 0.2 if (s.variable or everyday) else (1.0 if known is not None else 0.34)
                if cad.name in SHORT:
                    limit = min(limit, 0.34)
                # a bill is most of what a merchant charges; five similar meals picked out of
                # twenty restaurant visits are not a bill
                if s.variable and known is None and len(s.idx) < 0.5 * len(sub):
                    continue
                if noise <= limit:
                    kept.append(s)
            # more than two identical parallel "subscriptions" is a shopping habit
            levels = Counter(round(statistics.median(sub[i].amount for i in s.idx), 0) for s in kept)
            kept = [s for s in kept
                    if s.locked or levels[round(statistics.median(sub[i].amount for i in s.idx), 0)] <= 2]
            if not kept:
                continue
            score = sum(len(s.idx) * (0.5 + 0.5 * s.reg) for s in kept) - 1.5 * len(kept) - (0.5 if loose else 0.0)
            if score > best_score:
                best, best_score = kept, score
        if not best:
            break
        used = set()
        for s in best:
            s.idx = [remaining[i] for i in s.idx]
            used |= set(s.idx)
            accepted.append(s)
        remaining = [i for i in remaining if i not in used]
    return accepted, remaining


def _confidence(s: _Scored, n: int, noise: float, known, everyday: bool) -> float:
    cad = s.cad
    amount_score = max(s.stab, 0.8 * max(0.0, 1.0 - s.cv / 0.6)) if s.variable else s.stab
    nf = max(0.0, min(1.0, (n - cad.min_n + 1) / 3.0))
    conf = 0.10 + 0.30 * s.reg + 0.30 * amount_score + 0.20 * nf
    if known is not None and not known.aggregator:
        conf += 0.15
    if n < cad.min_n or (known is not None and known.aggregator and cad.name == "yearly" and n < 3):
        conf -= 0.30
    if n < 3:
        conf = min(conf, 0.75)  # seen twice: never better than "medium"
    conf -= 0.45 * noise * (0.5 if known is not None and known.aggregator else 1.0)
    if everyday:
        conf -= 0.25
    return round(max(0.0, min(0.99, conf)), 2)


# Currencies that are written without a decimal part.
NO_DECIMALS = {"¥", "JPY", "円", "₩", "KRW", "₫", "VND", "RP", "IDR", "CLP", "ISK", "FT", "HUF", "PYG", "UGX"}


class Currency(str):
    """A currency symbol or code that knows how many decimals its amounts are written with."""

    decimals: int

    def __new__(cls, symbol: str, decimals: Optional[int] = None):
        self = super().__new__(cls, symbol)
        self.decimals = (0 if symbol.strip().upper() in NO_DECIMALS else 2) if decimals is None else decimals
        return self


def money(x: float, cur: str = "$", cents: bool = True) -> str:
    """'$1,234.50', 'CHF 1,234.50' when the currency is written as letters, '¥1,235' for yen."""
    gap = " " if cur[-1:].isalpha() else ""
    places = getattr(cur, "decimals", None)
    if places is None:
        places = Currency(cur).decimals
    return f"{cur}{gap}{x:,.{places if cents else 0}f}"


def _month(d: date) -> str:
    return d.strftime("%b %Y")


def _segments(items: Sequence[Txn]) -> List[List[Txn]]:
    segs: List[List[Txn]] = []
    for t in items:
        if segs and _same(segs[-1][-1].amount, t.amount):
            segs[-1].append(t)
        else:
            segs.append([t])
    return segs


def _merge_reference_variants(groups, meta) -> None:
    """Fold 'ACME BOX K7QWZPA' and 'ACME BOX M2TTXQD' into one merchant, 'ACME BOX'.

    Some merchants append a new reference code to every charge. When several
    one-off descriptions differ only in a code-like last word, treat them as one.
    """
    by_prefix: Dict[str, List[str]] = defaultdict(list)
    for key in groups:
        if key.startswith("known:"):
            continue
        tokens = key.split()
        if len(tokens) >= 3 and len(tokens[-1]) >= 5 and tokens[-1].isalnum():
            by_prefix[" ".join(tokens[:-1])].append(key)
    for prefix, keys in by_prefix.items():
        need = 3
        if prefix in groups:
            need = 1 if all(any(c.isdigit() for c in k.split()[-1]) for k in keys) else 2
        if len(keys) < need or any(len(groups[k]) > 1 for k in keys):
            continue
        merged = groups.setdefault(prefix, [])
        meta.setdefault(prefix, (None, prefix))
        for k in keys:
            merged.extend(groups.pop(k))
            meta.pop(k, None)


_REFUND_WORDS_RE = re.compile(r"\b(REFUND(ED)?|REVERSAL|REVERSED|RETURN(ED)?|CREDIT|ADJUSTMENT)\b", re.I)
DENSE_GROUP = 250  # more charges than this at one merchant gets thinned before the search
MAX_GROUP = 600


def _thin(charges: List[Txn]) -> List[Txn]:
    """Keep a very busy merchant searchable.

    A price that turns up more often than weekly is shopping, not a subscription, so those
    charges are set aside. What is left is small enough to search in a moment.
    """
    if len(charges) <= DENSE_GROUP:
        return charges
    span = max(1, (charges[-1].date - charges[0].date).days)
    limit = span / 6.0 + 3
    counts = Counter(t.amount for t in charges)
    kept = [t for t in charges if counts[t.amount] <= limit]
    return kept if len(kept) <= MAX_GROUP else []


def _refunded(items: Sequence[Txn], refunds: List[Txn], part: bool) -> Tuple[int, float]:
    """What was given back against these charges, within 45 days after each one.

    Returns how many charges were refunded in full and the money returned in all. A smaller
    credit counts as a part refund of the charge before it when `part` is set.
    """
    used: set = set()
    count, back = 0, 0.0
    left = {}
    for n, t in enumerate(items):
        for i, r in enumerate(refunds):
            if i not in used and 0 <= (r.date - t.date).days <= 45 and _same(-r.amount, t.amount):
                used.add(i)
                count += 1
                back += t.amount
                break
        else:
            left[n] = t.amount
    if part:
        for i, r in enumerate(refunds):
            if i in used:
                continue
            for n in sorted(left, reverse=True):  # the latest charge before the credit
                t = items[n]
                if 0 <= (r.date - t.date).days <= 45 and 0 < -r.amount <= left[n] + 0.005:
                    used.add(i)
                    left[n] -= -r.amount
                    back += -r.amount
                    break
    return count, round(back, 2)


def detect(txns: Sequence[Txn], min_confidence: float = 0.5, currency: str = "$") -> Result:
    """Group transactions by merchant and report the ones that recur."""
    if not txns:
        return Result([], [], None, None, 0, min_confidence)
    start = min(t.date for t in txns)
    end = max(t.date for t in txns)
    ends: Dict[str, date] = {}  # each account is judged against its own last date
    for t in txns:
        if t.account not in ends or t.date > ends[t.account]:
            ends[t.account] = t.date
    big = big_charge(currency)
    if not isinstance(currency, Currency):
        currency = Currency(currency)

    def _money(x: float) -> str:
        return money(x, currency)

    groups: Dict[str, List[Txn]] = defaultdict(list)
    meta: Dict[str, Tuple[Optional[merchants.Known], str]] = {}
    keys: Dict[str, Optional[str]] = {}
    credits: List[Txn] = []
    for t in txns:
        if t.amount < 0:
            credits.append(t)
            continue
        key = keys.get(t.desc, "")
        if key == "":
            if is_non_spend(t.desc):
                key = None
            else:
                known = merchants.lookup(t.desc)
                norm = merchants.normalize(t.desc)
                key = f"known:{known.name}" if known else norm
                meta.setdefault(key, (known, norm))
            keys[t.desc] = key
        if key is not None:
            groups[key].append(t)

    _merge_reference_variants(groups, meta)

    # money that came back from a merchant we have charges for is a refund of those charges
    refunds: Dict[str, List[Txn]] = defaultdict(list)
    refund_keys: Dict[str, Optional[str]] = {}
    for t in credits:
        key = refund_keys.get(t.desc, "")
        if key == "":
            key = None
            if not is_own_card_payment(t.desc):
                text = re.sub(r"\s+", " ", _REFUND_WORDS_RE.sub(" ", t.desc)).strip(" -:")
                known = merchants.lookup(text)
                cand = f"known:{known.name}" if known else merchants.normalize(text)
                key = cand if cand in groups else None
            refund_keys[t.desc] = key
        if key is not None:
            refunds[key].append(t)

    findings: List[Finding] = []
    spotted: List[Spotted] = []

    for key, key_rows in groups.items():
        known, norm = meta[key]
        key_rows.sort(key=lambda t: t.date)
        every_charge = [t for t in key_rows if t.amount > 0]
        everyday = known is None and merchants.is_everyday(key_rows[0].desc)
        name = known.name if known else merchants.pretty(norm)
        category = known.category if known else merchants.guess_category(norm)
        group_findings: List[Finding] = []
        by_account: Dict[str, List[Txn]] = defaultdict(list)
        for t in key_rows:
            by_account[t.account].append(t)
        streams = []
        for account, all_rows in by_account.items():
            charges = _thin([t for t in all_rows if t.amount > 0])
            zero_rows = [t for t in all_rows if t.amount == 0]
            accepted = _analyse_group(charges, known, everyday)[0] if len(charges) >= 2 else []
            chained = {i for s in accepted for i in s.idx}
            given_back = sorted((r for r in refunds.get(key, ()) if r.account == account), key=lambda t: t.date)
            streams += [(s, charges, chained, zero_rows, given_back, ends[account]) for s in accepted]

        for s, charges, chained, zero_rows, given_back, account_end in streams:
            items = [charges[i] for i in s.idx]
            cad = s.cad
            if cad.name == "monthly" and len(items) >= FOUR_WEEKLY.min_n:
                gaps = [(b.date - a.date).days for a, b in zip(items, items[1:])]
                if all(FOUR_WEEKLY.lo <= g / max(1, round(g / 28.0)) <= FOUR_WEEKLY.hi for g in gaps):
                    cad = FOUR_WEEKLY
            noise = _noise(charges, s.idx, chained)
            conf = _confidence(s, len(items), noise, known, everyday)
            if s.variable:
                recent = [t.amount for t in items[-12:]]  # a year of bills, so seasons even out
                amount = round(sum(recent) / len(recent), currency.decimals)
            else:
                amount = items[-1].amount
            active = (account_end - items[-1].date).days <= cad.hi + 5
            is_bill = (
                s.variable
                or any(P2P_RE.search(t.desc) for t in items)
                or (known is not None and known.bill)
                or (known is None and merchants.is_bill_name(norm))
                or (amount >= big and cad.name != "yearly" and known is None)
            )
            # the same price at a merchant nobody knows, every week or two, or at a shop or
            # restaurant: far more often lunch or a haircut than a plan someone signed up for
            is_habit = (
                not is_bill and known is None and (cad.name in SHORT or everyday)
                and not PLAN_WORDS_RE.search(norm)
            )
            yearly = round(amount * cad.per_year, 2)
            f = Finding(
                name=name, key=key, category=category, cadence=cad.name, every=cad.every,
                amount=amount, yearly=yearly, confidence=conf,
                count=len(items), first=items[0].date, last=items[-1].date, active=active,
                kind="bill" if is_bill else ("habit" if is_habit else "subscription"), variable=s.variable,
                known=known is not None, cancel_url=known.cancel_url if known else None,
                next_expected=items[-1].date + timedelta(days=round(cad.days)) if active else None,
                charges=items, merchant=name,
            )
            # refunds: a charge that was given back is not a cost
            if given_back:
                latest = items[-min(len(items), cad.per_year if cad.per_year > 2 else 3):]
                # a smaller credit is a part refund, except at a store whose credits may be for something else
                back, returned = _refunded(latest, given_back, part=not (known is not None and known.aggregator))
                paid = sum(t.amount for t in latest)
                if returned > 0 and paid > 0:
                    f.refunded, f.recent, f.refunded_amount = back, len(latest), returned
                    f.yearly = round(yearly * max(0.0, 1.0 - returned / paid), 2)
                    if back == len(latest):
                        text = (f"{name}: every one of the last {back} charges was refunded, "
                                f"so it is counted as {_money(0)} a year")
                    elif _same(returned, sum(sorted((t.amount for t in latest), reverse=True)[:back])) and back:
                        text = (f"{name}: {back} of the last {len(latest)} charges {'was' if back == 1 else 'were'} "
                                f"refunded, so it is counted as "
                                f"{_money(f.yearly)} a year, not {_money(yearly)}")
                    else:
                        text = (f"{name}: {_money(returned)} of the {_money(paid)} charged over the last {len(latest)} "
                                f"charges was refunded, so it is counted as {_money(f.yearly)} a year, not {_money(yearly)}")
                    f.flags.append(Flag("refunded", text))
            # price increase
            if not s.variable:
                segs = _segments(items)
                if len(segs) >= 2:
                    old, new = segs[-2][-1].amount, segs[-1][0].amount
                    if new - old >= max(0.25, 0.02 * old) and (len(segs[-2]) >= 2 or len(segs[-1]) >= 2):
                        extra = round((new - old) * cad.per_year, 2)
                        f.flags.append(Flag(
                            "price_increase",
                            f"{name} went up from {_money(old)} to {_money(new)} {cad.per} in "
                            f"{_month(segs[-1][0].date)} (+{_money(extra)} a year)",
                            extra,
                        ))
            # free trial or intro price that converted to a full charge
            first = items[0]
            candidates = [t for i, t in enumerate(charges) if i not in chained] + zero_rows
            trial = [
                t for t in candidates
                if 0 < (first.date - t.date).days <= 35 and t.amount <= max(1.0, 0.3 * first.amount)
            ]
            if trial and (first.date - start).days > 20:
                t0 = max(trial, key=lambda t: t.date)
                label = "free trial" if t0.amount == 0 else f"{_money(t0.amount)} trial"
                f.flags.append(Flag(
                    "trial_converted",
                    f"{name}: {label} on {t0.date.strftime('%b %d, %Y')} turned into "
                    f"{_money(first.amount)} {cad.per} from {first.date.strftime('%b %d, %Y')}",
                ))
            group_findings.append(f)

        # duplicates: two live charges for the same service on the same schedule
        live = [f for f in group_findings if f.active and f.confidence >= min_confidence and f.kind != "habit"]
        done: set = set()
        for a in live:
            if id(a) in done:
                continue
            same = [b for b in live if b.cadence == a.cadence and id(b) not in done and (
                b is a or not (known is not None and known.aggregator and not _same(a.amount, b.amount)))]
            if len(same) < 2:
                continue
            done |= {id(b) for b in same}
            cheaper = min(b.yearly for b in same)
            per = next(c.per for c in CADENCES + [FOUR_WEEKLY] if c.name == a.cadence)
            amounts = [_money(b.amount) for b in same]
            times = "twice" if len(same) == 2 else f"{len(same)} times"
            text = (
                f"{name} is charged {times} {per} ({', '.join(amounts[:-1])} and {amounts[-1]}). "
                f"If one is a mistake that is {_money(cheaper)} a year"
            )
            for n, b in enumerate(same):
                b.flags.append(Flag("duplicate", text if n == 0 else "", cheaper if n == 0 else 0.0))
        if len(group_findings) > 1:
            for f in group_findings:
                f.name = f"{name} ({_money(f.amount)})"
        findings.extend(group_findings)

        if known is not None and not known.aggregator and not known.bill and not group_findings and every_charge:
            last = every_charge[-1]
            if (end - last.date).days <= 400 and last.amount >= 1.0:
                spotted.append(Spotted(known.name, known.category, last.amount, last.date, known.cancel_url))

    order = {"subscription": 0, "bill": 1, "habit": 2}
    findings.sort(key=lambda f: (not f.active, order.get(f.kind, 3), -f.yearly, f.name))
    spotted.sort(key=lambda s: -s.amount)
    return Result(findings, spotted, start, end, len(txns), min_confidence)


def anonymise(result: Result) -> Result:
    """The same result with every merchant name replaced by its category, for sharing."""
    shown = result.shown()
    totals = Counter(f.category for f in shown)
    seen: Counter = Counter()
    hidden: Dict[int, Finding] = {}
    for f in shown:
        seen[f.category] += 1
        word = f.category if f.category != "Other" else {"bill": "Bill", "habit": "Regular purchase"}.get(f.kind, "Subscription")
        label = f"{word} #{seen[f.category]}" if totals[f.category] > 1 else word
        names = sorted({f.name, f.merchant or f.name}, key=len, reverse=True)

        def scrub(text: str, names=names, label=label) -> str:
            for n in names:
                text = text.replace(n, label)
            return text

        hidden[id(f)] = replace(
            f, name=label, merchant=label, key=label, cancel_url=None,
            charges=[t._replace(desc=label) for t in f.charges],
            flags=[Flag(fl.kind, scrub(fl.text), fl.yearly_impact) for fl in f.flags],
        )
    cats = Counter(s.category for s in result.spotted)
    count: Counter = Counter()
    spotted = []
    for s in result.spotted:
        count[s.category] += 1
        word = s.category if s.category != "Other" else "Subscription"
        spotted.append(Spotted(f"{word} #{count[s.category]}" if cats[s.category] > 1 else word,
                               s.category, s.amount, s.when, None))
    return Result([hidden[id(f)] for f in shown], spotted, result.start, result.end,
                  result.transactions, result.min_confidence)
