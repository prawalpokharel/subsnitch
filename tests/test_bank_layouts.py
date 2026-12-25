"""Small hand-written files in the column layouts of the six preset banks.

Every row is invented. docs/bank-layouts.md says which layouts were confirmed
against a public source and which are best guesses.
"""
import datetime as dt

import pytest

from subsnitch.reader import ReadOptions, load_statement

CHASE_CARD = """Transaction Date,Post Date,Description,Category,Type,Amount,Memo
01/04/2026,01/05/2026,NETFLIX.COM,Bills & Utilities,Sale,-17.99,
01/09/2026,01/11/2026,TRADER JOE S #188,Groceries,Sale,-42.10,
01/15/2026,01/15/2026,AUTOMATIC PAYMENT - THANK YOU,,Payment,350.00,
"""

# rows end with an extra comma, and the description is quoted
CHASE_CHECKING = """Details,Posting Date,Description,Amount,Type,Balance,Check or Slip #
DEBIT,01/04/2026,"NETFLIX.COM",-17.99,DEBIT_CARD,1000.00,,
CREDIT,01/02/2026,"ACME CORP PAYROLL PPD ID: 123",2500.00,ACH_CREDIT,1017.99,,
DEBIT,01/03/2026,"TRADER JOE S #188, AUSTIN TX",-42.10,DEBIT_CARD,975.89,,
"""

AMEX_13 = """Date,Description,Card Member,Account #,Amount,Extended Details,Appears On Your Statement As,Address,City/State,Zip Code,Country,Reference,Category
01/04/2026,NETFLIX.COM,SAM EXAMPLE,-00000,17.99,"NETFLIX.COM
subscription",NETFLIX.COM,"100 EXAMPLE WAY","LOS GATOS
CA",95032,UNITED STATES,'320260040000000001',Entertainment-Other
01/15/2026,ONLINE PAYMENT - THANK YOU,SAM EXAMPLE,-00000,-350.00,ONLINE PAYMENT - THANK YOU,ONLINE PAYMENT - THANK YOU,,,,,'320260150000000002',
01/09/2026,TRADER JOE S #188,SAM EXAMPLE,-00000,42.10,,TRADER JOE S,,,,UNITED STATES,'320260090000000003',Merchandise & Supplies-Groceries
"""

AMEX_11 = """Date,Description,Amount,Extended Details,Appears On Your Statement As,Address,City/State,Zip Code,Country,Reference,Category
01/04/2026,NETFLIX.COM,17.99,NETFLIX.COM,NETFLIX.COM,,,,UNITED STATES,'1',Entertainment-Other
01/15/2026,ONLINE PAYMENT - THANK YOU,-350.00,,,,,,,'2',
01/09/2026,TRADER JOE S #188,42.10,,,,,,UNITED STATES,'3',Merchandise & Supplies-Groceries
"""

AMEX_5 = """Date,Description,Card Member,Account #,Amount
01/04/2026,NETFLIX.COM,SAM EXAMPLE,-00000,17.99
01/09/2026,TRADER JOE S #188,SAM EXAMPLE,-00000,42.10
01/15/2026,ONLINE PAYMENT - THANK YOU,SAM EXAMPLE,-00000,-350.00
"""

AMEX_3 = """Date,Description,Amount
01/04/2026,NETFLIX.COM,17.99
01/09/2026,TRADER JOE S #188,42.10
01/15/2026,ONLINE PAYMENT - THANK YOU,-350.00
"""

APPLE_8 = """Transaction Date,Clearing Date,Description,Merchant,Category,Type,Amount (USD),Purchased By
01/04/2026,01/05/2026,NETFLIX.COM 866-579-7172 CA,Netflix,Entertainment,Purchase,17.99,Sam Example
01/09/2026,01/10/2026,TRADER JOE S #188 AUSTIN TX,Trader Joe's,Grocery,Purchase,42.10,Sam Example
01/15/2026,01/15/2026,ACH DEPOSIT INTERNET TRANSFER FROM ACCOUNT ENDING IN 0000,Ach Deposit Internet Transfer,Payment,Payment,-350.00,Sam Example
"""

APPLE_7 = """Transaction Date,Clearing Date,Description,Merchant,Category,Type,Amount (USD)
01/04/2026,01/05/2026,NETFLIX.COM 866-579-7172 CA,Netflix,Entertainment,Purchase,17.99
01/09/2026,01/10/2026,TRADER JOE S #188 AUSTIN TX,Trader Joe's,Grocery,Purchase,42.10
01/15/2026,01/15/2026,ACH DEPOSIT INTERNET TRANSFER,Ach Deposit,Payment,Payment,-350.00
"""

CAPITAL_ONE_CARD = """Transaction Date,Posted Date,Card No.,Description,Category,Debit,Credit
2026-01-04,2026-01-05,0000,NETFLIX.COM,Entertainment,17.99,
2026-01-09,2026-01-10,0000,TRADER JOE S #188,Merchandise,42.10,
2026-01-15,2026-01-15,0000,CAPITAL ONE AUTOPAY PYMT,Payment/Credit,,350.00
"""

# column order as found in a public project README, matched by name
CAPITAL_ONE_360 = """Account Number,Transaction Date,Transaction Amount,Transaction Type,Transaction Description,Balance
0000,01/04/26,17.99,Debit,Debit Card Purchase - NETFLIX COM,982.01
0000,01/09/26,42.10,Debit,Debit Card Purchase - TRADER JOE S 188,939.91
0000,01/15/26,350.00,Credit,Deposit from ACME CORP PAYROLL,1289.91
"""

# credits are negative numbers in the Credit column
CITI = """Status,Date,Description,Debit,Credit
Cleared,01/04/2026,"NETFLIX.COM                 LOS GATOS    CA",17.99,
Cleared,01/09/2026,"TRADER JOE S #188           AUSTIN       TX",42.10,
Cleared,01/15/2026,"AUTOPAY 000000000000000RAUTOPAY AUTO-PMT",,-350.00
"""

CITI_MEMBER = """Status,Date,Description,Debit,Credit,Member Name
Cleared,01/04/2026,NETFLIX.COM,17.99,,SAM EXAMPLE
Cleared,01/09/2026,TRADER JOE S #188,42.10,,SAM EXAMPLE
Cleared,01/15/2026,AUTOPAY AUTO-PMT,,-350.00,SAM EXAMPLE
"""

BOFA_CARD = """Posted Date,Reference Number,Payee,Address,Amount
01/04/2026,24000000000000000000001,"NETFLIX.COM","LOS GATOS    CA ",-17.99
01/09/2026,24000000000000000000002,"TRADER JOE S #188","AUSTIN       TX ",-42.10
01/15/2026,24000000000000000000003,"PAYMENT - THANK YOU","",350.00
"""

BOFA_CHECKING = """Description,,Summary Amt.
Beginning balance as of 01/01/2026,,"1,000.00"
Total credits,,"2,500.00"
Total debits,,"-60.09"
Ending balance as of 01/31/2026,,"3,439.91"

Date,Description,Amount,Running Bal.
01/01/2026,Beginning balance as of 01/01/2026,,"1,000.00"
01/04/2026,"CHECKCARD 0103 NETFLIX.COM LOS GATOS CA 24000000000000000000001",-17.99,"982.01"
01/09/2026,"CHECKCARD 0108 TRADER JOE S #188 AUSTIN TX",-42.10,"939.91"
01/15/2026,"ACME CORP DES:PAYROLL ID:000000 INDN:SAM EXAMPLE",2500.00,"3,439.91"
"""

# the same checking export if debits were written as positive numbers
BOFA_CHECKING_POSITIVE = BOFA_CHECKING.replace("-17.99", "17.99").replace("-42.10", "42.10").replace(
    "2500.00,", "-2500.00,")

CASES = [
    ("chase card", CHASE_CARD, "Chase card", None),
    ("chase checking", CHASE_CHECKING, "Chase checking", None),
    ("amex 13 columns", AMEX_13, "American Express", None),
    ("amex 11 columns", AMEX_11, "American Express", None),
    ("amex 5 columns", AMEX_5, "American Express", None),
    ("amex 3 columns, auto", AMEX_3, "auto-detected columns", None),
    ("amex 3 columns, preset", AMEX_3, "American Express", "amex"),
    ("apple card family", APPLE_8, "Apple Card", None),
    ("apple card single", APPLE_7, "Apple Card", None),
    ("capital one card", CAPITAL_ONE_CARD, "Capital One card", None),
    ("capital one 360", CAPITAL_ONE_360, "Capital One 360", None),
    ("citi", CITI, "Citi card", None),
    ("citi with member name", CITI_MEMBER, "Citi card", None),
    ("bofa card", BOFA_CARD, "Bank of America card", None),
    ("bofa checking", BOFA_CHECKING, "Bank of America checking", None),
    ("bofa checking, positive debits", BOFA_CHECKING_POSITIVE, "Bank of America checking", None),
]


@pytest.mark.parametrize("name,text,label,preset", CASES, ids=[c[0] for c in CASES])
def test_bank_layout(tmp_path, name, text, label, preset):
    path = tmp_path / "export.csv"
    path.write_text(text, encoding="utf-8")
    txns, info = load_statement(str(path), ReadOptions(preset=preset))
    assert info.layout == label
    assert len(txns) == 3
    by_desc = {("NETFLIX" in t.desc.upper().replace(" ", "")): t for t in txns}
    netflix = by_desc[True]
    assert netflix.amount == 17.99
    assert netflix.date == dt.date(2026, 1, 4)
    amounts = sorted(t.amount for t in txns)
    assert amounts[1:] == [17.99, 42.10]
    assert amounts[0] < 0  # the payment or deposit is money in
