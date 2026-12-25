"""Turn a detection result into a terminal table, an HTML report, a card and JSON."""

from __future__ import annotations

import html
import json
import os
import sys
from typing import Dict, List, Optional, Sequence

from . import __version__
from .detect import Finding, Result, anonymise, money
from .reader import FileInfo

REPORT_MARK = "<title>subsnitch report</title>"  # how subsnitch knows a report is one of its own
CARD_MARK = 'aria-label="Subscription summary card"'
PROJECTION = (
    "Per year is a projection, not what you have paid so far: the latest charge times how often it "
    "comes round in a year (12 for a monthly charge, 52 for a weekly one). A refunded charge is not counted."
)

DISCLAIMER = (
    "subsnitch is an informational tool. It guesses from patterns in your statement, can be wrong, "
    "and does not give financial advice."
)

# --------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------


def skipped_line(info: FileInfo) -> str:
    """One line saying how many rows of a file were left out and why, or '' when none were."""
    parts = [f"{n:,} with {why}" for why, n in sorted(info.skipped_why.items(), key=lambda kv: -kv[1])]
    text = ""
    if info.skipped:
        rows = "row was" if info.skipped == 1 else "rows were"
        text = f"{info.skipped:,} {rows} left out ({', '.join(parts)})"
    if info.cut_lines:
        cut = f"{info.cut_lines:,} over-long line{'s were' if info.cut_lines != 1 else ' was'} cut short"
        text = f"{text}; {cut}" if text else cut
    return f"{os.path.basename(info.path)}: {text}. Run with --verbose to see how the file was read." if text else ""


class Style:
    def __init__(self, stream=None, color: Optional[bool] = None):
        stream = stream or sys.stdout
        if color is None:
            color = (
                (hasattr(stream, "isatty") and stream.isatty() and os.environ.get("TERM") != "dumb")
                or bool(os.environ.get("FORCE_COLOR"))
            ) and not os.environ.get("NO_COLOR")
        self.color = color
        enc = (getattr(stream, "encoding", None) or "ascii").lower()
        self.unicode = "utf" in enc

    def paint(self, text: str, *codes: str) -> str:
        if not self.color or not codes:
            return text
        return f"\033[{';'.join(codes)}m{text}\033[0m"

    def ch(self, uni: str, plain: str) -> str:
        return uni if self.unicode else plain


BOLD, DIM, RED, GREEN, YELLOW, CYAN, MAGENTA = "1", "2", "31", "32", "33", "36", "35"

_GLYPHS: Dict[str, List[str]] = {
    "0": ["###", "# #", "# #", "# #", "###"],
    "1": [" # ", "## ", " # ", " # ", "###"],
    "2": ["###", "  #", "###", "#  ", "###"],
    "3": ["###", "  #", "###", "  #", "###"],
    "4": ["# #", "# #", "###", "  #", "  #"],
    "5": ["###", "#  ", "###", "  #", "###"],
    "6": ["###", "#  ", "###", "# #", "###"],
    "7": ["###", "  #", "  #", "  #", "  #"],
    "8": ["###", "# #", "###", "# #", "###"],
    "9": ["###", "# #", "###", "  #", "###"],
    ",": ["  ", "  ", "  ", " #", "# "],
    ".": [" ", " ", " ", " ", "#"],
}


def big_number(text: str, st: Style) -> List[str]:
    block = st.ch("██", "##")
    rows = ["", "", "", "", ""]
    for chx in text:
        glyph = _GLYPHS.get(chx)
        if glyph is None:
            continue
        for i in range(5):
            rows[i] += "".join(block if c == "#" else "  " for c in glyph[i]) + "  "
    return rows


def _fit(text: str, width: int, st: Style) -> str:
    if len(text) <= width:
        return text.ljust(width)
    return text[: width - 1] + st.ch("…", "~")


def _conf_cell(f: Finding, st: Style) -> str:
    label = f.confidence_label
    dots = {"high": 3, "medium": 2, "low": 1}[label]
    bar = st.ch("●", "*") * dots + st.ch("○", ".") * (3 - dots)
    colour = {"high": GREEN, "medium": YELLOW, "low": RED}[label]
    return st.paint(bar, colour) + " " + f"{label:<6}"


def _note(f: Finding, st: Style) -> str:
    parts = []
    kinds = {fl.kind for fl in f.flags}
    if "price_increase" in kinds:
        parts.append(st.paint(st.ch("↑ price up", "price up"), YELLOW))
    if "duplicate" in kinds:
        parts.append(st.paint(st.ch("⧉ charged more than once", "charged more than once"), RED))
    if "trial_converted" in kinds:
        parts.append(st.paint("trial converted", MAGENTA))
    if f.refunded:
        parts.append(st.paint(f"{f.refunded} of last {f.recent} refunded", CYAN))
    elif f.refunded_amount:
        parts.append(st.paint("part refunded", CYAN))
    if f.variable:
        parts.append(st.paint("amount varies", DIM))
    return ", ".join(parts)


def _table(findings: Sequence[Finding], st: Style, cur: str, start_at: int = 1) -> List[str]:
    try:
        term = os.get_terminal_size().columns
    except OSError:
        term = 100
    name_w = max(16, min(34, max((len(f.name) for f in findings), default=16), term - 76))
    charge_w = max([9] + [len(money(f.amount, cur)) for f in findings])
    year_w = max([10] + [len(money(f.yearly, cur)) for f in findings])
    head = (f"  {'#':>2}  {'Merchant':<{name_w}}  {'Category':<11} {'Every':<8} {'Charge':>{charge_w}} "
            f"{'Per year':>{year_w}}  {'Confidence':<10}  Notes")
    lines = [st.paint(head, DIM), st.paint("  " + st.ch("─", "-") * (len(head) - 2), DIM)]
    for i, f in enumerate(findings, start_at):
        lines.append(
            f"  {i:>2}  {st.paint(_fit(f.name, name_w, st), BOLD)}  {_fit(f.category, 11, st)} {f.every:<8} "
            f"{money(f.amount, cur):>{charge_w}} {st.paint(f'{money(f.yearly, cur):>{year_w}}', BOLD)}  "
            f"{_conf_cell(f, st)}  {_note(f, st)}"
        )
    return lines


def render_terminal(result: Result, infos: Sequence[FileInfo], cur: str = "$", st: Optional[Style] = None,
                    report_path: Optional[str] = None, card_path: Optional[str] = None, verbose: bool = False,
                    replaced: bool = False) -> str:
    st = st or Style()
    out: List[str] = [""]
    arrow = st.ch("→", "to")
    dot = st.ch(" · ", " | ")
    span = ""
    if result.start and result.end:
        span = f"{dot}{result.start.strftime('%b %Y')} {arrow} {result.end.strftime('%b %Y')}"
    files = f"{len(infos)} file" + ("s" if len(infos) != 1 else "")
    out.append(st.paint(f"  subsnitch{dot}{files}{dot}{result.transactions:,} transactions{span}", DIM))
    if verbose:
        for info in infos:
            cols = ", ".join(f"{k}={v!r}" for k, v in info.columns.items())
            out.append(st.paint(f"    {os.path.basename(info.path)}: {info.layout} ({cols})", DIM))
            for note in info.notes:
                out.append(st.paint(f"      {note}", DIM))
    for info in infos:
        if info.sign_guessed and info.spend_sign:
            other = "negative" if info.spend_sign == "positive" else "positive"
            why = f" ({info.sign_why})" if info.sign_why else ""
            out.append(st.paint(
                f"  {os.path.basename(info.path)}: purchases read as the {info.spend_sign} numbers{why}. "
                f"Wrong way round? Add --spend-sign {other}", DIM))
    for info in infos:
        left_out = skipped_line(info)
        if left_out:
            out.append(st.paint("  " + left_out, DIM))
    for info in infos:
        for warning in info.warnings:
            out.append("  " + st.paint("Check this: ", YELLOW, BOLD) + warning)
    out.append("")

    subs, bills, stopped, habits = result.subscriptions(), result.bills(), result.stopped(), result.habits()
    if not subs and not bills and not stopped and not habits:
        out.append("  No recurring charges found in this statement.")
        months = ((result.end - result.start).days / 30.4) if result.start and result.end else 0
        if months < 4:
            n_months = max(1, round(months))
            out.append(st.paint(f"  This statement covers about {n_months} month{'s' if n_months != 1 else ''}. "
                                "A charge has to "
                                "show up a few times to count,", DIM))
            out.append(st.paint("  so try a longer date range or pass several statement files at once.", DIM))
        for info in infos:
            if info.sign_guessed and info.spend_sign:
                other = "negative" if info.spend_sign == "positive" else "positive"
                out.append(f"  I read purchases in {os.path.basename(info.path)} as {info.spend_sign} numbers. "
                           f"If your purchases are the {other} ones,")
                out.append(f"  run again with --spend-sign {other}.")
        out.append(st.paint("  If the wrong columns were used, run with --verbose to see them and set them with", DIM))
        out.append(st.paint("  --date-col, --desc-col and --amount-col.", DIM))
        if result.spotted:
            out += _spotted_lines(result, st, cur)
        out += ["", st.paint("  " + DISCLAIMER, DIM), ""]
        return "\n".join(out)

    n = len(subs)
    out.append(f"  You are paying for {st.paint(str(n), BOLD)} recurring subscription" + ("s" if n != 1 else "") + ":")
    out.append("")
    big = big_number(f"{result.yearly_total:,.0f}", st)
    for i, row in enumerate(big):
        lead = st.paint(f"{cur:>3} ", GREEN, BOLD) if i == 0 else " " * (max(3, len(cur)) + 1)
        tail = st.paint("  a year", BOLD) if i == 4 else ""
        out.append("  " + lead + st.paint(row, GREEN, BOLD) + tail)
    out.append("")
    out.append(f"  That is {st.paint(money(result.monthly_total, cur), BOLD)} a month "
               f"({money(result.yearly_total, cur)} a year to the cent), if every charge keeps coming.")
    out.append("")
    if subs:
        out += _table(subs, st, cur)
    flags = [(f, fl) for f, fl in result.flags() if fl.text]
    if flags:
        out.append("")
        out.append(st.paint("  Worth a look", BOLD))
        for f, fl in flags:
            if f.kind == "habit":
                continue
            colour = {"price_increase": YELLOW, "duplicate": RED, "trial_converted": MAGENTA}.get(fl.kind, CYAN)
            out.append("  " + st.paint(st.ch("▸", ">"), colour) + " " + fl.text)
    if bills:
        out.append("")
        out.append(st.paint(f"  Regular bills (not counted above){dot}{money(result.bills_yearly_total, cur)} a year", BOLD))
        out += _table(bills, st, cur)
    if habits:
        out.append("")
        out.append(st.paint(f"  Regular habits, probably not subscriptions (not counted above){dot}"
                            f"{money(result.habits_yearly_total, cur)} a year", BOLD))
        out.append(st.paint("  If one of these is a delivery or plan you signed up for, that is what it costs.", DIM))
        out += _table(habits, st, cur)
    if stopped:
        out.append("")
        out.append(st.paint("  Looks stopped (no recent charge, not counted above)", BOLD))
        for f in stopped:
            out.append(st.paint(
                f"      {f.name}{dot}{money(f.amount, cur)} every {f.every}{dot}last charged {f.last.strftime('%b %d, %Y')}", DIM))
    if result.spotted:
        out += _spotted_lines(result, st, cur)
    links = [(f.name.split(" (")[0], f.cancel_url) for f in subs if f.cancel_url]
    seen = set()
    links = [x for x in links if not (x in seen or seen.add(x))]
    if links:
        out.append("")
        out.append(st.paint("  Where to manage or cancel (subsnitch never opens these or logs in for you)", BOLD))
        width = max(len(n) for n, _ in links)
        for name, url in links:
            out.append(f"      {name:<{width}}  {st.paint(url, CYAN)}")
    out.append("")
    out.append(st.paint("  Per year = the latest charge x how often it comes round in a year. A projection, not a bill.", DIM))
    if report_path:
        out.append(f"  Full report saved to {st.paint(report_path, BOLD)}"
                   + (" (replaced the report from your last run)" if replaced else ""))
    if card_path:
        out.append(f"  Shareable card saved to {st.paint(card_path, BOLD)}")
    out.append(st.paint("  " + DISCLAIMER, DIM))
    out.append("")
    return "\n".join(out)


def _spotted_lines(result: Result, st: Style, cur: str) -> List[str]:
    dot = st.ch(" · ", " | ")
    lines = ["", st.paint("  Also spotted (seen too few times to be sure, not counted above)", BOLD)]
    for s in result.spotted[:8]:
        lines.append(st.paint(f"      {s.name}{dot}{money(s.amount, cur)} on {s.when.strftime('%b %d, %Y')}", DIM))
    return lines


# --------------------------------------------------------------------------
# JSON
# --------------------------------------------------------------------------


def to_json(result: Result, infos: Sequence[FileInfo], cur: str = "$") -> str:
    def finding(f: Finding) -> dict:
        return {
            "name": f.name, "category": f.category, "kind": f.kind, "cadence": f.cadence,
            "amount": f.amount, "monthly_cost": round(f.monthly, 2), "yearly_cost": f.yearly,
            "confidence": f.confidence, "confidence_label": f.confidence_label, "active": f.active,
            "amount_varies": f.variable, "charges_seen": f.count,
            "recent_charges_refunded": f.refunded, "recent_charges_checked": f.recent,
            "recent_amount_refunded": f.refunded_amount,
            "first_charge": f.first.isoformat(), "last_charge": f.last.isoformat(),
            "next_expected": f.next_expected.isoformat() if f.next_expected else None,
            "cancel_url": f.cancel_url,
            "flags": [{"kind": fl.kind, "text": fl.text} for fl in f.flags if fl.text],
        }

    return json.dumps({
        "version": __version__,
        "period": {"start": result.start.isoformat() if result.start else None,
                   "end": result.end.isoformat() if result.end else None},
        "transactions": result.transactions,
        "currency": cur,
        "yearly_cost_means": PROJECTION,
        "subscriptions_yearly_total": result.yearly_total,
        "subscriptions_monthly_total": result.monthly_total,
        "bills_yearly_total": result.bills_yearly_total,
        "habits_yearly_total": result.habits_yearly_total,
        "findings": [finding(f) for f in result.shown()],
        "also_spotted": [{"name": s.name, "amount": s.amount, "date": s.when.isoformat()} for s in result.spotted],
        "files": [{"file": os.path.basename(i.path), "layout": i.layout, "columns": i.columns,
                   "rows": i.rows, "skipped": i.skipped, "skipped_why": i.skipped_why,
                   "long_lines_cut": i.cut_lines, "purchases_are": i.spend_sign,
                   "purchases_sign_guessed": i.sign_guessed, "warnings": i.warnings} for i in infos],
        "disclaimer": DISCLAIMER,
    }, indent=2)


# --------------------------------------------------------------------------
# Card (SVG)
# --------------------------------------------------------------------------


def render_card(result: Result, cur: str = "$", hide_names: bool = False) -> str:
    """A square 1080x1080 SVG summary that is safe to share."""
    if hide_names:
        result = anonymise(result)
    subs = result.subscriptions()
    top = [(f.name, f) for f in subs][:6]
    e = html.escape
    total = money(result.yearly_total, cur, cents=False)
    size = 230 if len(total) <= 6 else (190 if len(total) <= 8 else 150)
    rows = []
    max_y = max((f.yearly for _, f in top), default=1.0) or 1.0
    y = 600
    for name, f in top:
        if len(name) > 30:
            name = name[:29] + "…"
        bar = max(12, int(460 * f.yearly / max_y))
        rows.append(
            f'<text x="90" y="{y}" class="sn-row">{e(name)}</text>'
            f'<text x="990" y="{y}" class="sn-row sn-amt" text-anchor="end">{e(money(f.yearly, cur, cents=False))}/yr</text>'
            f'<rect x="90" y="{y + 14}" width="{bar}" height="6" rx="3" fill="#3ddc97" opacity="0.85"/>'
        )
        y += 64
    more = len(subs) - len(top)
    if more > 0:
        rows.append(f'<text x="90" y="{y}" class="sn-more">and {more} more</text>')
    count = len(subs)
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1080 1080" width="1080" height="1080" role="img" aria-label="Subscription summary card">
<defs><linearGradient id="bg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#0d1321"/><stop offset="1" stop-color="#1b1035"/></linearGradient></defs>
<style>
text{{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Helvetica,Arial,sans-serif;fill:#f4f6fb}}
.sn-kicker{{font-size:38px;font-weight:600;letter-spacing:6px;fill:#9aa4bf}}
.sn-total{{font-weight:800;fill:#3ddc97}}
.sn-sub{{font-size:44px;font-weight:500;fill:#d4d9e8}}
.sn-row{{font-size:36px;font-weight:500}}
.sn-amt{{font-weight:700}}
.sn-more{{font-size:30px;fill:#9aa4bf}}
.sn-foot{{font-size:28px;fill:#7d87a3}}
</style>
<rect width="1080" height="1080" fill="url(#bg)"/>
<text x="90" y="150" class="sn-kicker">MY SUBSCRIPTIONS COST</text>
<text x="84" y="{150 + size}" class="sn-total" font-size="{size}">{e(total)}</text>
<text x="90" y="{150 + size + 70}" class="sn-sub">a year. That is {e(money(result.monthly_total, cur))} a month</text>
<text x="90" y="{150 + size + 126}" class="sn-sub">across {count} recurring charge{"s" if count != 1 else ""}.</text>
{"".join(rows)}
<text x="90" y="1030" class="sn-foot">Found offline with subsnitch. No account, no upload.</text>
</svg>'''


# --------------------------------------------------------------------------
# HTML report
# --------------------------------------------------------------------------

_CSS = """
:root{color-scheme:light dark;--bg:#f6f7fb;--card:#fff;--ink:#141826;--mute:#667085;--line:#e4e7ef;--accent:#0f9d6c;--warn:#b54708;--bad:#c22f2f}
@media(prefers-color-scheme:dark){:root{--bg:#0d1321;--card:#161d30;--ink:#eef1f8;--mute:#9aa4bf;--line:#273149;--accent:#3ddc97;--warn:#f5b54a;--bad:#ff7b7b}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Helvetica,Arial,sans-serif}
main{max-width:980px;margin:0 auto;padding:32px 20px 64px}
h1{font-size:15px;letter-spacing:.12em;text-transform:uppercase;color:var(--mute);margin:0 0 8px}
h2{font-size:20px;margin:40px 0 12px}
.hero{background:var(--card);border:1px solid var(--line);border-radius:20px;padding:32px}
.total{font-size:clamp(56px,12vw,112px);font-weight:800;line-height:1;color:var(--accent);margin:4px 0}
.hero p{margin:6px 0 0;color:var(--mute);font-size:18px}.hero b{color:var(--ink)}
.wrap{overflow-x:auto;background:var(--card);border:1px solid var(--line);border-radius:16px}
table{border-collapse:collapse;width:100%;min-width:640px}
th,td{text-align:left;padding:12px 14px;border-bottom:1px solid var(--line);vertical-align:top}
th{font-size:12px;letter-spacing:.08em;text-transform:uppercase;color:var(--mute)}
tr:last-child td{border-bottom:0}td.num,th.num{text-align:right;font-variant-numeric:tabular-nums}
.name{font-weight:650}.small{color:var(--mute);font-size:13px}
.pill{display:inline-block;border-radius:999px;padding:2px 10px;font-size:12px;font-weight:600;border:1px solid var(--line);margin:2px 4px 0 0}
.high{color:var(--accent)}.medium{color:var(--warn)}.low{color:var(--bad)}
.warn{color:var(--warn);border-color:currentColor}.bad{color:var(--bad);border-color:currentColor}
ul.flags{list-style:none;padding:0;margin:0}ul.flags li{background:var(--card);border:1px solid var(--line);border-left:4px solid var(--warn);border-radius:10px;padding:12px 14px;margin:8px 0}
ul.flags li.duplicate{border-left-color:var(--bad)}
a{color:var(--accent)}
.cardbox{display:grid;gap:16px;grid-template-columns:minmax(0,420px) 1fr;align-items:start}
@media(max-width:720px){.cardbox{grid-template-columns:1fr}}
.cardbox svg{width:100%;height:auto;border-radius:16px;display:block}
button{font:inherit;font-weight:600;padding:10px 16px;border-radius:10px;border:1px solid var(--line);background:var(--card);color:var(--ink);cursor:pointer}
label{display:block;margin:0 0 12px}
footer{margin-top:40px;color:var(--mute);font-size:13px}
"""

_JS = """
const box=document.getElementById('hide');const named=document.getElementById('card-named');
function hidden(){return !box||box.checked;}
function sync(){if(named)named.style.display=hidden()?'none':'block';
document.getElementById('card-hidden').style.display=hidden()?'block':'none';}
if(box)box.addEventListener('change',sync);sync();
document.getElementById('save').addEventListener('click',()=>{
const svg=document.querySelector(hidden()?'#card-hidden svg':'#card-named svg');
const data=new XMLSerializer().serializeToString(svg);
const img=new Image();
img.onload=()=>{const c=document.createElement('canvas');c.width=1080;c.height=1080;
c.getContext('2d').drawImage(img,0,0,1080,1080);
const a=document.createElement('a');a.download='subsnitch-card.png';a.href=c.toDataURL('image/png');a.click();};
img.src='data:image/svg+xml;charset=utf-8,'+encodeURIComponent(data);});
"""


def _rows_html(findings: Sequence[Finding], cur: str) -> str:
    e = html.escape
    out = []
    for f in findings:
        pills = []
        for fl in f.flags:
            if fl.kind == "price_increase":
                pills.append('<span class="pill warn">price went up</span>')
            elif fl.kind == "duplicate":
                pills.append('<span class="pill bad">charged more than once</span>')
            elif fl.kind == "trial_converted":
                pills.append('<span class="pill warn">trial converted</span>')
            elif fl.kind == "refunded":
                pills.append(f'<span class="pill">{f.refunded} of last {f.recent} refunded</span>' if f.refunded
                             else '<span class="pill">part refunded</span>')
        if f.variable:
            pills.append('<span class="pill">amount varies</span>')
        link = ""
        if f.cancel_url and f.cancel_url.startswith("https://"):
            link = f' <a href="{e(f.cancel_url, quote=True)}" rel="noopener noreferrer" target="_blank">manage or cancel</a>'
        nxt = f"next around {f.next_expected.strftime('%b %d')}" if f.next_expected else f"last {f.last.strftime('%b %d, %Y')}"
        out.append(
            f"<tr><td><div class='name'>{e(f.name)}</div>"
            f"<div class='small'>{e(f.category)} &middot; seen {f.count} times &middot; {e(nxt)}{link}</div>"
            f"<div>{''.join(pills)}</div></td>"
            f"<td>every {e(f.every)}</td><td class='num'>{e(money(f.amount, cur))}</td>"
            f"<td class='num'><b>{e(money(f.yearly, cur))}</b></td>"
            f"<td class='{f.confidence_label}'>{f.confidence_label} <span class='small'>({int(round(f.confidence * 100))}%)</span></td></tr>"
        )
    return "".join(out)


def _table_html(findings: Sequence[Finding], cur: str) -> str:
    return (
        "<div class='wrap'><table><thead><tr><th>Merchant</th><th>How often</th><th class='num'>Charge</th>"
        "<th class='num'>Per year</th><th>Confidence</th></tr></thead><tbody>"
        + _rows_html(findings, cur) + "</tbody></table></div>"
    )


def render_html(result: Result, infos: Sequence[FileInfo], cur: str = "$", hide_names: bool = False) -> str:
    e = html.escape
    if hide_names:
        result = anonymise(result)
    subs, bills, stopped, habits = result.subscriptions(), result.bills(), result.stopped(), result.habits()
    period = ""
    if result.start and result.end:
        period = f"{result.start.strftime('%b %d, %Y')} to {result.end.strftime('%b %d, %Y')}"
    parts = [
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>",
        "<meta name='viewport' content='width=device-width,initial-scale=1'>",
        f"<meta name='referrer' content='no-referrer'>{REPORT_MARK}",
        f"<style>{_CSS}</style></head><body><main>",
        "<section class='hero'><h1>Your recurring subscriptions cost</h1>",
        f"<div class='total'>{e(money(result.yearly_total, cur, cents=False))}</div>",
        f"<p>a year ({e(money(result.yearly_total, cur))} to the cent). "
        f"That is <b>{e(money(result.monthly_total, cur))}</b> a month across "
        f"<b>{len(subs)}</b> recurring charge{'s' if len(subs) != 1 else ''}.</p>",
        f"<p class='small'>{result.transactions:,} transactions read, {e(period)}. "
        "This file was made on your computer and nothing was uploaded.</p>",
        f"<p class='small'>{e(PROJECTION)}</p></section>",
    ]
    for info in infos:
        if info.sign_guessed and info.spend_sign:
            other = "negative" if info.spend_sign == "positive" else "positive"
            why = f" ({info.sign_why})" if info.sign_why else ""
            parts.append(f"<p class='small'>{e(os.path.basename(info.path))}: purchases read as the "
                         f"{e(info.spend_sign)} numbers{e(why)}. If that is the wrong way round, run again with "
                         f"<code>--spend-sign {other}</code>.</p>")
    for info in infos:
        for warning in info.warnings:
            parts.append(f"<ul class='flags'><li><b>Check this:</b> {e(warning)}</li></ul>")
    if subs:
        parts += ["<h2>Subscriptions</h2>", _table_html(subs, cur)]
    else:
        parts.append("<h2>Subscriptions</h2><p>No recurring subscriptions were found. A longer date range usually helps.</p>")
    flags = [(f, fl) for f, fl in result.flags() if fl.text and f.kind != "habit"]
    if flags:
        parts.append("<h2>Worth a look</h2><ul class='flags'>")
        parts += [f"<li class='{e(fl.kind)}'>{e(fl.text)}.</li>" for _, fl in flags]
        parts.append("</ul>")
    if subs:
        parts += [
            "<h2>Shareable card</h2><div class='cardbox'><div>",
            "" if hide_names else f"<div id='card-named'>{render_card(result, cur, False)}</div>",
            f"<div id='card-hidden'>{render_card(result, cur, True)}</div></div><div>",
            "<p class='small'>Merchant names are hidden in this report.</p>" if hide_names else
            "<label><input type='checkbox' id='hide'> Hide merchant names</label>",
            "<button id='save' type='button'>Save card as PNG</button>",
            "<p class='small'>The image is drawn in your browser. Nothing is sent anywhere.</p></div></div>",
        ]
    if bills:
        parts += [f"<h2>Regular bills <span class='small'>not counted above, {e(money(result.bills_yearly_total, cur))} a year</span></h2>",
                  _table_html(bills, cur)]
    if habits:
        parts += ["<h2>Regular habits <span class='small'>probably not subscriptions, not counted above, "
                  f"{e(money(result.habits_yearly_total, cur))} a year</span></h2>",
                  "<p class='small'>The same price at the same place every week or two, at a merchant subsnitch "
                  "does not know. More often lunch or a haircut than something you signed up for. If one of these is "
                  "a delivery or plan you signed up for, the last column is what it costs you a year.</p>",
                  _table_html(habits, cur)]
    if stopped:
        parts += ["<h2>Looks stopped <span class='small'>no recent charge, not counted above</span></h2>",
                  _table_html(stopped, cur)]
    if result.spotted:
        parts.append("<h2>Also spotted <span class='small'>seen too few times to be sure</span></h2><div class='wrap'><table><tbody>")
        for s in result.spotted:
            parts.append(f"<tr><td class='name'>{e(s.name)}</td><td>{e(s.category)}</td>"
                         f"<td class='num'>{e(money(s.amount, cur))}</td><td>{e(s.when.strftime('%b %d, %Y'))}</td></tr>")
        parts.append("</tbody></table></div>")
    parts.append("<h2>How your files were read</h2><div class='wrap'><table><tbody>")
    for info in infos:
        cols = ", ".join(f"{k}: {v}" for k, v in info.columns.items())
        notes = "; ".join(info.notes)
        parts.append(f"<tr><td class='name'>{e(os.path.basename(info.path))}</td><td>{e(info.layout)}</td>"
                     f"<td class='small'>{e(cols)}<br>{info.rows:,} rows read"
                     f"{'<br>' + e(skipped_line(info)) if skipped_line(info) else ''}"
                     f"{'<br>' + e(notes) if notes else ''}</td></tr>")
    parts.append("</tbody></table></div>")
    parts.append(
        f"<footer><p>{e(DISCLAIMER)} Check each charge against your statement before acting on it. "
        "Links go to each service's own website. subsnitch never logs in or cancels anything for you.</p>"
        f"<p>Made with subsnitch {e(__version__)}.</p></footer>"
    )
    if subs:
        parts.append(f"<script>{_JS}</script>")
    parts.append("</main></body></html>")
    return "".join(parts)
