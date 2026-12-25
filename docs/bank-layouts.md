# Bank export layouts: what is confirmed and what is a guess

subsnitch has never been run on a real statement. The presets were written from column layouts
that other open-source projects and help pages publish, checked on 2026-12-09. The test file
[`tests/test_bank_layouts.py`](../tests/test_bank_layouts.py) holds a small invented file in each
layout below.

"Confirmed" means the header row was seen in a public source. It does not mean a real export was
parsed. Banks change their exports without notice, so if a preset is wrong the automatic column
detection and the `--date-col`, `--desc-col` and `--amount-col` options still apply.

| Export | Header row | Status | Source |
| --- | --- | --- | --- |
| Chase card | `Transaction Date,Post Date,Description,Category,Type,Amount,Memo` | Confirmed. Purchases are negative. | [gist with sample rows](https://gist.github.com/fmaclen/dd0f0b8f2aeb477f3f6b271dce4a7b6f), [bank2ynab config](https://raw.githubusercontent.com/bank2ynab/bank2ynab/master/bank2ynab.conf) |
| Chase checking | `Details,Posting Date,Description,Amount,Type,Balance,Check or Slip #` | Confirmed. Debits are negative, and each data row ends with an extra comma. | [beancount-chase-bank test data](https://raw.githubusercontent.com/mtlynch/beancount-chase-bank/master/beancount_chase/checking_test.py) |
| American Express, 13 columns | `Date,Description,Card Member,Account #,Amount,Extended Details,Appears On Your Statement As,Address,City/State,Zip Code,Country,Reference,Category` | Confirmed. Purchases are positive. | [pfin amex parser](https://pkg.go.dev/git.sr.ht/~mendelmaleh/pfin/parser/amex), [beancount.io notes](https://beancount.io/tools/csv-to-beancount/amex.md) |
| American Express, 11 columns | `Date,Description,Amount,Extended Details,Appears On Your Statement As,Address,City/State,Zip Code,Country,Reference,Category` | Confirmed. | [amex2qif](https://github.com/jmcameron/amex2qif) |
| American Express, 5 and 3 columns | `Date,Description,Card Member,Account #,Amount` and `Date,Description,Amount` | Guess. Not seen written out anywhere. The 3-column form is only treated as Amex with `--preset amex`. | none |
| Apple Card | `Transaction Date,Clearing Date,Description,Merchant,Category,Type,Amount (USD),Purchased By` | Column names confirmed. Purchases are positive. The last column may be missing on single-holder cards. Date format and `Type` values are a guess. | [Tiller community script](https://community.tiller.com/t/apple-card-easy-import-with-google-apps-script/28601), [beancount.io notes](https://beancount.io/tools/csv-to-beancount/apple-card.md) |
| Capital One card | `Transaction Date,Posted Date,Card No.,Description,Category,Debit,Credit` | Confirmed, with `YYYY-MM-DD` dates. That both columns are positive is inferred from importers. | [pfin capitalone parser](https://pkg.go.dev/git.sr.ht/~mendelmaleh/pfin/parser/capitalone), [hledger rules](https://raw.githubusercontent.com/simonmichael/hledger/master/examples/csv/banking/capital-one.csv.rules) |
| Capital One 360 | `Account Number,Transaction Date,Transaction Amount,Transaction Type,Transaction Description,Balance` | Column names confirmed, matched by name in any order. Date format and the `Debit`/`Credit` type values are a guess. | [capital-one-recurring-expenses README](https://github.com/wgwz/capital-one-recurring-expenses) |
| Citi card | `Status,Date,Description,Debit,Credit` with an optional cardholder column | Confirmed. Credits are negative numbers in the Credit column. | [beancount.io notes](https://beancount.io/tools/csv-to-beancount/citi.md), [gnucash-user post](https://lists.gnucash.org/pipermail/gnucash-user/2019-March/083441.html) |
| Bank of America card | `Posted Date,Reference Number,Payee,Address,Amount` | Guess for the column names. A public importer config confirms five columns with the date first, the payee third and a signed amount last. | [bank2ynab config](https://raw.githubusercontent.com/bank2ynab/bank2ynab/master/bank2ynab.conf) |
| Bank of America checking | summary lines, a blank line, then `Date,Description,Amount,Running Bal.` | Partly confirmed: a summary block above the header and the header names. The exact summary text is a guess. | [bank2ynab config](https://raw.githubusercontent.com/bank2ynab/bank2ynab/master/bank2ynab.conf), [beancount.io notes](https://beancount.io/tools/csv-to-beancount/bank-of-america.md) |

For both Bank of America layouts the sources disagree on whether purchases are negative, so those
presets do not assume a sign. subsnitch works it out from the rows, and `--spend-sign` overrides it.
