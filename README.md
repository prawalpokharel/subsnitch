# subsnitch

**Find every subscription hiding in your bank statement, and what it really costs you a year. Offline, free, no account.**

```bash
pipx install git+https://github.com/prawalpokharel/subsnitch
```

```bash
subsnitch statement.csv
```

![subsnitch finding $1,450 a year of subscriptions in a terminal](docs/demo.gif)

No statement handy? `subsnitch --demo` runs it on a made-up one.

## What you get

```text
  You are paying for 11 recurring subscriptions:

    $   ██          ██  ██  ██████  ██████
      ████          ██  ██  ██      ██  ██
        ██          ██████  ██████  ██  ██
        ██      ██      ██      ██  ██  ██
      ██████  ██        ██  ██████  ██████    a year

  That is $120.81 a month ($1,449.68 a year to the cent), if every charge keeps coming.

   #  Merchant                Category    Every       Charge   Per year  Confidence  Notes
   1  Netflix                 Streaming   month       $17.99    $215.88  ●●● high    ↑ price up
   2  Tidycar Wash Club       Memberships week         $4.00    $208.00  ●●● high
   3  Audible                 Books       month       $14.95    $179.40  ●●● high    trial converted
   4  Hulu ($9.99)            Streaming   month        $9.99    $119.88  ●●● high    ⧉ charged more than once
   ...

  Worth a look
  ▸ Netflix went up from $15.49 to $17.99 a month in Apr 2026 (+$30.00 a year)
  ▸ Audible: $0.99 trial on May 14, 2026 turned into $14.95 a month from Jun 13, 2026
  ▸ Hulu is charged twice a month ($9.99 and $9.99). If one is a mistake that is $119.88 a year
```

It also writes `subsnitch-report.html` next to you: the same findings as a page you can open in any
browser, with a link to each service's own account page and a square summary card you can save as an
image, with or without merchant names.

**What "a year" means.** The yearly figure is a projection, not a total of what you have paid. It is
the latest charge multiplied by how often that charge comes round in a year: 52 for weekly, 26 for
every two weeks, 13 for every four weeks, 12 for monthly, 6, 4, 2 and 1 for the slower ones. A bill
whose amount varies uses the average of its last twelve charges. A charge that was refunded is not
counted.

## Never used a terminal?

A terminal is a window where you type commands. You only need it for a minute.

1. **Open it.** On a Mac, press Cmd+Space, type `Terminal` and press Enter. On Windows, press the
   Windows key, type `PowerShell` and press Enter.
2. **Check for Python.** Type `python3 --version` (on Windows, `py --version`) and press Enter. If you
   see a version number, go to step 3. If you see an error, install Python from
   [python.org/downloads](https://www.python.org/downloads/), tick "Add Python to PATH" if the Windows
   installer offers it, then close the terminal and open it again.
3. **Install pipx**, the tool that installs subsnitch. On a Mac:

   ```bash
   python3 -m pip install --user pipx && python3 -m pipx ensurepath
   ```

   On Windows:

   ```bash
   py -m pip install --user pipx; py -m pipx ensurepath
   ```

   Close the terminal and open it again so it picks up the change.
4. **Install subsnitch** with the `pipx install` line at the top of this page.
5. **Try it** with `subsnitch --demo`. Nothing of yours is read. It makes up a statement first.

To remove it later, run `pipx uninstall subsnitch-cli`.

The package is called `subsnitch-cli`. A package named plain `subsnitch` on PyPI is an unrelated
project, so install with the line at the top of this page and not with `pip install subsnitch`.

## How to use it

1. **Get a CSV of your transactions.** Log in to your bank or card website, find *Download*, *Export* or
   *Statements*, and choose CSV. A year or more of history works best.
2. **Install** with the line at the top. It needs [pipx](https://pipx.pypa.io) (or use
   `uvx --from git+https://github.com/prawalpokharel/subsnitch subsnitch statement.csv`).
3. **Run it**: type `subsnitch `, drag the CSV file into the terminal window, and press Enter.

```bash
subsnitch card.csv checking.csv
```

```bash
subsnitch ~/Downloads/statements/
```

```bash
subsnitch statement.csv --card card.svg --hide-names
```

Several files are merged. When two files are overlapping exports of the same account, the repeated
rows are counted once. Files whose dates do not overlap are read as one account continuing. Rows that
could not be read (no date, no amount) are counted and reported on one line, never dropped silently. The same charge on two different cards is kept, and flagged as a duplicate.

Each run writes `subsnitch-report.html` in the folder you are in and replaces the report from your last
run. If a file with that name is there and subsnitch did not make it, the report goes to
`subsnitch-report-2.html`. Use `--out` to choose the place yourself, or `--no-report` to skip it.
With `--out` and `--card`, subsnitch stops with a message when the name you give belongs to a file it
did not make, and it never writes over a statement you asked it to read.

`--hide-names` replaces merchant names with their category ("Streaming #1") in the report, the card,
the terminal output and the JSON. Card and account numbers in a description (any run of twelve or
more digits) are always shown as `XXXX`.

## What it detects

- **Charges that repeat** every week, two weeks, four weeks, month, two months, quarter, six months
  or year, allowing for dates that drift by a few days and for the odd missed month.
- **Price increases**, with what the rise costs you a year.
- **Free trials and intro prices that converted** into a full charge.
- **Duplicates**: two or more live charges for the same service. Several plans at one merchant for
  the same price are told apart by the day of the month each one falls on, and each is listed.
- **Refunds**: a charge that was given back within 45 days is taken out of the yearly cost, and the
  finding says how much. A part refund ($20 back on $54.99) is taken off too, except at app and games
  stores, where a small credit may be for something else.
- **Stopped subscriptions** are listed separately and left out of the total. With several files, a
  charge is called stopped only against the last date of its own account, so a card whose export ends
  in August is not marked stopped because another file runs to November.
- **Regular bills** are listed separately too, so the headline number is about subscriptions. A
  charge counts as a bill when its amount varies (utilities), when it is paid through Zelle, Venmo or
  Cash App (rent to a landlord), when its name says rent, mortgage, loan, insurance or similar, or when
  it is a fixed charge of about $300 or more at a merchant subsnitch does not know (scaled for
  currencies with small units, such as ₹ or kr).
- **Regular habits** get their own section, outside the total: the same price at the same place every
  week or two, at a merchant subsnitch does not know and whose name does not say club, plan, kit,
  membership or similar. That is more often a weekly lunch than something you signed up for, and
  a statement cannot tell the two apart. So the section shows what each one costs a year and what
  they add up to: if one of them is a delivery you signed up for, the number is there to see.
- Payments to your own card ("PAYMENT THANK YOU"), transfers between your own accounts, cash
  withdrawals, bank interest and fees, and pay coming in are not listed. A row is only set aside when
  the whole description says so: "PLANET FITNESS AUTOPAY" names a merchant and is kept.
- Every finding has a **confidence** rating. Unsure ones are hidden unless you pass `--all`.

A charge has to be seen **three times** before it is called recurring, at well-known services too. The
one exception is a yearly charge, which is listed after two (three would need over two years of
statements) and is then never rated better than "medium". A well-known service seen once or twice is
mentioned under "Also spotted" and not counted.

Groceries, fuel, coffee, restaurants and rideshares with changing amounts are ordinary shopping and
are left out. Names are not guessed past what the statement says: a charge from a games or app store
is listed under the store's name, not as a particular membership.

## Privacy

subsnitch reads your files on your own computer and that is all it does. It makes no network
requests, has no telemetry, needs no account or API key, and has no dependencies beyond Python
itself. It never logs in anywhere and never cancels anything. The cancel links are plain links to each
service's own website, and they are only opened if you click them.

## Supported files

Column layouts are detected automatically: a single signed amount column or separate debit and
credit columns, either sign convention, most date formats, comma, semicolon or tab separated files,
UTF-8, UTF-16 and Windows encodings, and files with summary lines above the header or no header at all.
Amounts can carry any currency symbol or code ($, £, €, ₹, CHF, kr, CA$), with either a point or a
comma as the decimal mark. The report uses the currency found in the file, or pass `--currency`.
Files are read row by row, so a very large export does not need to fit in memory at once.

Named presets exist for **Chase, American Express, Apple Card, Capital One, Citi and Bank of
America** exports. They are picked automatically, or force one with `--preset chase`
(`subsnitch --list-presets` shows them all). The presets come from published column layouts and have
not been tried on real exports. [docs/bank-layouts.md](docs/bank-layouts.md) lists the source for each
one and says which parts are guesses.

subsnitch has to work out whether purchases are written as positive or negative numbers. It looks at
rows from shops and subscription services (purchases) and rows of pay and benefits (income), then at
which sign most rows have. It then reads the file both ways and keeps the reading that finds charges
at well-known services. Whenever it had to work the sign out, it prints which one it used, and
`--spend-sign` settles it by hand. When
every date in a file could be read as month/day or day/month, it picks the reading that keeps the rows
in date order, and warns you when it cannot tell.

If a file is read wrongly, point at the columns yourself by name or number:

```bash
subsnitch bank.csv --date-col "Booked" --desc-col "Text" --amount-col 4
```

| Option | What it does |
| --- | --- |
| `--date-col`, `--desc-col`, `--amount-col` | choose the columns |
| `--debit-col`, `--credit-col` | for files with separate money-out and money-in columns |
| `--spend-sign positive\|negative` | say whether purchases are positive or negative numbers |
| `--dayfirst` | read 03/04/2026 as 3 April |
| `--out PATH`, `--no-report`, `--open` | where the HTML report goes, skip it, or open it when done |
| `--card PATH` | write the summary card as an SVG |
| `--hide-names` | show categories in place of merchant names, everywhere |
| `--currency SYMBOL` | print this currency symbol (default: the one in your file, or $) |
| `--json` | print the findings as JSON |
| `--min-confidence 0.6`, `--all` | show fewer or more findings |
| `--verbose` | show how each file's columns were read |

## How accurate is it?

The test suite builds made-up statements with planted subscriptions among roughly 800 ordinary
purchases (groceries, fuel, coffee at one price, restaurants, a barber every six weeks) and writes them
in ten different bank layouts. On the 24 statements that `tests/test_detect.py` builds, subsnitch
found 312 of the 312 planted charges with 0 false alarms. The test fails if those counts change, and it fails
outright below 97% precision or recall. The bundled `examples/statement.csv` is one of those
statements. Harder cases have their own tests: a checking account with rent, transfers and pay
(`tests/test_checking_accounts.py`), an account that is mostly income, refunds, damaged files and
other currencies (`tests/test_edge_cases.py`), and several plans at one merchant or several accounts
at once (`tests/test_plans_accounts_refunds.py`).

Those numbers are for synthetic data that the rules were tuned on, so they say little about your
bank. Real statements are messier: treat every finding as a prompt to go and check, and expect some
misses and false alarms. A short statement will miss things, because a charge has to appear three
times first.

```bash
pip install -e ".[dev]"
```

```bash
pytest
```

## Not financial advice

subsnitch is an informational tool. It guesses from patterns in the files you give it and it can be
wrong. It does not give financial, legal or tax advice. Check every charge against your own
statement before you act on it.

## Contributing

The merchant table lives in [`src/subsnitch/merchants.py`](src/subsnitch/merchants.py) and the bank
presets in [`src/subsnitch/reader.py`](src/subsnitch/reader.py). Additions are welcome. Please never
attach a real statement to an issue. Share only the header row, or a few rows with invented values.

## Licence

MIT. See [LICENSE](LICENSE).
