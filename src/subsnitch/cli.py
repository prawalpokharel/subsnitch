"""Command line entry point."""

from __future__ import annotations

import argparse
import glob
import os
import sys
from collections import Counter
from typing import List, Optional, Sequence, Tuple

from . import __version__
from .detect import Currency, Result, anonymise, detect
from .reader import PRESETS, FileInfo, ReadOptions, SubsnitchError, Txn, load_statement, merge_files
from .render import CARD_MARK, REPORT_MARK, Style, render_card, render_html, render_terminal, to_json

DEFAULT_REPORT = "subsnitch-report.html"

EXAMPLES = """\
examples:
  subsnitch statement.csv                     find recurring charges in one statement
  subsnitch card.csv checking.csv             several statements at once
  subsnitch ~/Downloads/statements/           every CSV in a folder
  subsnitch --demo                            try it on a made-up statement
  subsnitch statement.csv --card card.svg --hide-names
                                              a shareable card without merchant names
  subsnitch bank.csv --date-col "Booked" --desc-col "Text" --amount-col 4
                                              tell it which columns to use

Everything runs on this computer. No account, no upload, no internet needed.
subsnitch is an informational tool and does not give financial advice.
"""


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="subsnitch",
        description="Find every recurring charge in your bank or card statement CSVs and what each costs a year.",
        epilog=EXAMPLES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("files", nargs="*", metavar="FILE", help="statement CSV files, or a folder of them")
    p.add_argument("--demo", action="store_true", help="make up a sample statement and analyse it")
    g = p.add_argument_group("reading the file")
    g.add_argument("--preset", metavar="BANK", help="force a known export layout: " + ", ".join(PRESETS))
    g.add_argument("--date-col", metavar="NAME", help="column with the date (name or number)")
    g.add_argument("--desc-col", metavar="NAME", help="column with the merchant or description")
    g.add_argument("--amount-col", metavar="NAME", help="column with the amount")
    g.add_argument("--debit-col", metavar="NAME", help="column with money out, when debits and credits are separate")
    g.add_argument("--credit-col", metavar="NAME", help="column with money in, when debits and credits are separate")
    g.add_argument("--spend-sign", choices=["positive", "negative"],
                   help="whether purchases are positive or negative numbers in the amount column")
    g.add_argument("--dayfirst", action="store_true", help="read 03/04/2026 as 3 April, not March 4")
    o = p.add_argument_group("output")
    o.add_argument("--out", metavar="PATH", default=DEFAULT_REPORT,
                   help="where to write the HTML report (default: subsnitch-report.html)")
    o.add_argument("--no-report", action="store_true", help="do not write the HTML report")
    o.add_argument("--open", action="store_true", help="open the HTML report in your browser when done")
    o.add_argument("--card", metavar="PATH", help="also write a shareable summary card (SVG image)")
    o.add_argument("--hide-names", action="store_true", help="replace merchant names with categories everywhere: the report, the card and the screen")
    o.add_argument("--json", action="store_true", help="print the findings as JSON and nothing else")
    o.add_argument("--min-confidence", type=float, default=0.5, metavar="0-1",
                   help="hide findings below this confidence (default: 0.5)")
    o.add_argument("--all", action="store_true", help="show every finding, however unsure")
    o.add_argument("--currency", metavar="SYMBOL",
                   help="currency symbol to print (default: the one in your file, or $)")
    o.add_argument("--verbose", action="store_true", help="show how each file's columns were read")
    o.add_argument("--no-color", action="store_true", help="plain text output")
    p.add_argument("--list-presets", action="store_true", help="list the built-in bank layouts and exit")
    p.add_argument("--version", action="version", version=f"subsnitch {__version__}")
    return p


def _expand(paths: List[str]) -> List[str]:
    out: List[str] = []
    for raw in paths:
        path = os.path.expanduser(raw.strip().strip('"').strip("'"))
        if os.path.isdir(path):
            found = sorted(glob.glob(os.path.join(path, "*.csv")) + glob.glob(os.path.join(path, "*.CSV")))
            found = sorted(set(found))
            if not found:
                raise SubsnitchError(f"There are no CSV files in the folder {path!r}.")
            out.extend(found)
        elif any(c in path for c in "*?[") and not os.path.exists(path):
            found = sorted(glob.glob(path))
            if not found:
                raise SubsnitchError(f"No files match {raw!r}.")
            out.extend(found)
        else:
            out.append(path)
    seen = set()
    return [p for p in out if not (os.path.abspath(p) in seen or seen.add(os.path.abspath(p)))]


BOTH_SIGNS_LIMIT = 200_000  # rows; beyond this the second reading is skipped to keep things quick


def _flip(txns: Sequence[Txn]) -> List[Txn]:
    return [t._replace(amount=-t.amount + 0.0) for t in txns]


def _recognised(txns: Sequence[Txn]) -> int:
    """How many well-known merchants turn up as recurring charges when the amounts are read this way."""
    return len({f.key for f in detect(txns, 0.5).findings if f.known and f.confidence >= 0.5})


def analyse(paths: List[str], opts: ReadOptions, min_confidence: float,
            currency: Optional[str] = None) -> Tuple[Result, List[FileInfo], str]:
    """Read the files and find recurring charges. Returns the result, the file notes and the currency.

    When a file does not say whether purchases are the positive or the negative numbers,
    both readings are tried and the one that finds charges at well-known merchants wins.
    If neither does and nothing at all turns up, the other reading is tried once. Either
    way the user is told which reading was used.
    """
    per_file: List[List[Txn]] = []
    infos: List[FileInfo] = []
    for path in paths:
        txns, info = load_statement(path, opts)
        per_file.append(txns)
        infos.append(info)

    def other(sign: Optional[str]) -> str:
        return "negative" if sign == "positive" else "positive"

    for i, info in enumerate(infos):
        txns = per_file[i]
        if not info.sign_guessed or len(txns) > BOTH_SIGNS_LIMIT:
            continue
        if not (any(t.amount > 0 for t in txns) and any(t.amount < 0 for t in txns)):
            continue
        flipped = _flip(txns)
        if _recognised(flipped) > _recognised(txns):
            per_file[i] = flipped
            info.spend_sign = other(info.spend_sign)
            info.sign_why = "that reading finds charges at well-known subscription services"

    if currency is None:
        seen = Counter(i.currency for i in infos if i.currency)
        currency = seen.most_common(1)[0][0] if seen else "$"
    # yen has no decimal part, but a file that writes one keeps it
    currency = Currency(currency)
    if currency.decimals == 0 and any(t.amount != int(t.amount) for txns in per_file for t in txns):
        currency = Currency(currency, 2)
    result = detect(merge_files(per_file, infos), min_confidence, currency)
    guessed = [i for i, info in enumerate(infos) if info.sign_guessed]
    if guessed and not result.shown():
        second = detect(merge_files([_flip(t) if i in guessed else t for i, t in enumerate(per_file)], infos),
                        min_confidence, currency)
        if second.shown():
            for i in guessed:
                info = infos[i]
                old = info.spend_sign
                info.spend_sign = other(old)
                info.sign_why = f"reading them as {old} found nothing"
                info.warnings.append(
                    f"Reading purchases in {os.path.basename(info.path)} as {old} numbers found nothing, so I "
                    f"read them as {info.spend_sign} numbers instead. If the list below looks like your income "
                    f"or card payments, run again with --spend-sign {old}."
                )
            result = second
    return result, infos, currency


def _free_path(path: str, ours) -> str:
    """Return path, or path-2, path-3... when a file that is not ours is already there."""
    if not os.path.exists(path) or ours(path):
        return path
    stem, ext = os.path.splitext(path)
    n = 2
    while os.path.exists(f"{stem}-{n}{ext}") and not ours(f"{stem}-{n}{ext}"):
        n += 1
    return f"{stem}-{n}{ext}"


def _starts_with_mark(path: str, mark: str) -> bool:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return mark in fh.read(800)
    except OSError:
        return False


def _is_our_report(path: str) -> bool:
    return _starts_with_mark(path, REPORT_MARK)


def _is_our_card(path: str) -> bool:
    return _starts_with_mark(path, CARD_MARK)


def _safe_target(path: str, inputs: Sequence[str], ours, flag: str) -> str:
    """Refuse to write over a statement, or over any file subsnitch did not make itself."""
    if any(os.path.exists(i) and os.path.exists(path) and os.path.samefile(i, path) for i in inputs) or \
            os.path.abspath(path) in {os.path.abspath(i) for i in inputs}:
        raise SubsnitchError(
            f"{path!r} is one of the statements you asked me to read, so I will not write over it.\n"
            f"  Pick a different name with {flag}."
        )
    if os.path.isdir(path):
        raise SubsnitchError(f"{path!r} is a folder. Give {flag} a file name, for example {flag} my-report.html.")
    if os.path.exists(path) and not ours(path):
        raise SubsnitchError(
            f"A file called {path!r} is already there and subsnitch did not make it, so I left it alone.\n"
            f"  Pick a different name with {flag}, or move that file out of the way first."
        )
    return path


def _write(path: str, text: str) -> None:
    try:
        folder = os.path.dirname(os.path.abspath(path))
        os.makedirs(folder, exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
    except OSError as exc:
        raise SubsnitchError(f"I couldn't write {path!r}: {exc.strerror or exc}. Try a different --out location.") from exc


def run(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.list_presets:
        for key, (label, layouts) in PRESETS.items():
            print(f"{key:<11} {label}: " + ", ".join(sorted({lay.label for lay in layouts})))
        return 0

    files = list(args.files)
    if args.demo:
        from .demo import generate, render_csv, write_demo

        demo_bytes = render_csv(generate()[0], "chase")

        def _is_demo(path: str) -> bool:
            try:
                with open(path, "rb") as fh:
                    return fh.read() == demo_bytes
            except OSError:
                return False

        demo_path = _free_path("subsnitch-demo-statement.csv", _is_demo)
        write_demo(demo_path)
        files.append(demo_path)
        if not args.json:
            print(f"\n  Made a pretend statement at {demo_path} (all rows are invented).")
    if not files:
        parser.print_usage(sys.stderr)
        print(
            "\nGive me a statement to read, for example:\n\n    subsnitch statement.csv\n\n"
            "No file handy? Try  subsnitch --demo  to see it work on a made-up statement.\n"
            "To get a CSV, log in to your bank or card website and look for Download, Export or\n"
            "Statements, then choose CSV (sometimes called Spreadsheet or Excel CSV).",
            file=sys.stderr,
        )
        return 2
    if not 0.0 <= args.min_confidence <= 1.0:
        raise SubsnitchError("--min-confidence needs a number between 0 and 1, for example 0.6.")

    opts = ReadOptions(
        preset=args.preset, date_col=args.date_col, desc_col=args.desc_col, amount_col=args.amount_col,
        debit_col=args.debit_col, credit_col=args.credit_col, spend_sign=args.spend_sign, dayfirst=args.dayfirst,
    )
    if bool(args.debit_col) != bool(args.credit_col):
        raise SubsnitchError("--debit-col and --credit-col go together. Give both, or use --amount-col.")
    paths = _expand(files)
    if args.currency is not None and not args.currency.strip():
        raise SubsnitchError('--currency needs a symbol or code, for example --currency "£".')

    # Work out where the output goes before any reading, so a bad name fails at once. Nothing is
    # ever written over a statement, or over a file that subsnitch did not make.
    report_path = card_path = None
    if not args.no_report and not args.json:
        if args.out == DEFAULT_REPORT:
            report_path = _free_path(args.out, _is_our_report)
        else:
            report_path = _safe_target(args.out, paths, _is_our_report, "--out")
    if args.card:
        card_path = args.card if args.card.lower().endswith(".svg") else args.card + ".svg"
        card_path = _safe_target(card_path, paths, _is_our_card, "--card")
        if report_path and os.path.abspath(card_path) == os.path.abspath(report_path):
            raise SubsnitchError("--out and --card point at the same file. Give them different names.")

    result, infos, cur = analyse(paths, opts, 0.0 if args.all else args.min_confidence,
                                 args.currency.strip() if args.currency else None)
    if args.hide_names:
        result = anonymise(result)

    replaced = False
    if report_path:
        replaced = os.path.exists(report_path)
        _write(report_path, render_html(result, infos, cur, args.hide_names))
    if card_path:
        _write(card_path, render_card(result, cur, args.hide_names))

    if args.json:
        print(to_json(result, infos, cur))
        return 0
    style = Style(color=False) if args.no_color else Style()
    print(render_terminal(result, infos, cur, style, report_path, card_path, args.verbose, replaced))
    if args.open and report_path:
        import webbrowser

        webbrowser.open("file://" + os.path.abspath(report_path))
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    try:
        if hasattr(sys.stdout, "reconfigure"):
            try:
                sys.stdout.reconfigure(errors="replace")
            except (ValueError, OSError):
                pass
        return run(argv)
    except SubsnitchError as exc:
        print(f"\nsubsnitch: {exc}\n", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nStopped.", file=sys.stderr)
        return 130
    except BrokenPipeError:
        return 0


if __name__ == "__main__":
    sys.exit(main())
