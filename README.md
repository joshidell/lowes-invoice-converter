# Lowe's Invoice Converter

A small self-hosted web app that turns a Lowe's Pro account **invoice export** (`.xls` or `.csv`) into a **vendor-invoice import workbook** for construction accounting software. It was written for ProContractor-style Vendor Invoice imports, and the workbook layout is configurable.

You upload an export, link each Lowe's account to a job, pick a cost code for each invoice (or line), choose a due date, and download one workbook with one vendor invoice per job, a distribution line per item, and a payment row.

Not affiliated with or endorsed by Lowe's or any accounting vendor. Python standard library plus `openpyxl` and `xlrd`. No database, no build step.

## Features

- Reads Lowe's invoice exports, including descriptions that contain commas, credits, and promotional-discount rows.
- Checks that item amounts, tax, adjustments, and the amount outstanding tie out before an invoice can be exported.
- Spreads tax across items so every line carries its share.
- Links Lowe's accounts to jobs, with optional master and miscellaneous accounts that stay general-ledger only.
- Groups by due date, rolls each account into one vendor invoice, and fills a copy of the import template.
- **Optional** job, cost-code, and account lookup from your own endpoint. Without it, you type those values.

## Get the code

```bash
git clone https://github.com/joshidell/lowes-invoice-converter.git
cd lowes-invoice-converter
```

## Setup

**Setting this up with an AI assistant, or on a NAS?** See [AGENTS.md](AGENTS.md) for a step-by-step guide with checks after every step, configuration details, common failures and what not to expose.

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # optional; edit as needed
set -a; . ./.env; set +a    # load settings into the environment
python app/server.py
```

Open <http://127.0.0.1:8080/>.

With Docker:

```bash
docker build -t lowes-invoice-converter .
cp .env.example .env.docker   # then set HOST=0.0.0.0, DATA_DIR=/data, OUT_DIR=/out, no quotes
docker run --rm -p 127.0.0.1:8080:8080 -v "$PWD/data:/data" -v "$PWD/out:/out" --env-file .env.docker lowes-invoice-converter
```

The app has **no login**. It binds to `127.0.0.1` by default. If you expose it, put it behind your own authentication and HTTPS.

## Configuration

All settings are environment variables. See [`.env.example`](.env.example) for the full list.

| Variable | Default | Meaning |
| --- | --- | --- |
| `HOST`, `PORT` | `127.0.0.1`, `8080` | Where the app listens |
| `DATA_DIR`, `OUT_DIR` | `./data`, `./out` | Saved statements and finished workbooks |
| `TEMPLATE` | built automatically | Path to your own import template |
| `VENDOR_ID` | `VENDOR01` | Vendor id written to the workbook (8 letters or digits at most) |
| `CASH_ACCOUNT` | `1000` | Cash account on the payment row |
| `PROJECT_COST_ACCOUNT` | `5000` | Account used on project-cost lines |
| `COMPANY`, `DIVISION`, `PAYMENT_TERMS`, `SALES_TAX_AUTHORITY`, `TAXABLE`, `COMPENSATION` | see `.env.example` | Other fixed workbook fields. All defaults are neutral examples; set your own accounting system's codes |
| `MASTER_ACCOUNT_LAST4`, `MISC_ACCOUNT_LAST4` | empty | Optional accounts that default to general ledger only |
| `JOB_LOOKUP_URL` | empty | Optional lookup endpoint (below) |
| `JOB_LOOKUP_TOKEN` or `JOB_LOOKUP_TOKEN_FILE` | empty | Optional bearer token, directly or from a file |
| `TLS_CERT`, `TLS_KEY` | empty | Optional HTTPS certificate and key |

If `TEMPLATE` is not set, a header-only workbook is built by `app/make_template.py`. Use your accounting system's real import template for production use, and check the output against its import guide.

### Optional job lookup

Set `JOB_LOOKUP_URL` to an MCP-over-HTTP endpoint (JSON-RPC 2.0 `POST`, plain JSON responses). The app sends `initialize`, then calls three tools with no arguments. Each returns JSON text:

| Tool | Returns |
| --- | --- |
| `list_jobs` | `{"jobs": [{"job_number": "5001", "name": "Sample One"}]}` |
| `list_cost_codes` | `{"codes": [{"code": "03.10", "description": "Framing", "division": "", "division_title": ""}]}` |
| `list_accounts` | `{"accounts": [{"number": "6000", "name": "Supplies", "type": "", "class": "", "transaction_type": ""}]}` |

If the endpoint needs a token, put it in `JOB_LOOKUP_TOKEN_FILE` (a file holding just the token) or `JOB_LOOKUP_TOKEN`. The app sends it as `Authorization: Bearer <token>`. Results stay in memory. A **Refresh projects** button appears when a lookup is configured.

**With `JOB_LOOKUP_URL` unset**, the app makes no network calls and the job, cost-code, and account boxes become plain text fields: type the value and press Enter. In that mode a line can't be switched between project cost and general ledger from the invoice list. Mark the account as **GL only** on the Account links page instead.

## Example

Input, [`examples/sample-statement.csv`](examples/sample-statement.csv) (fake data):

```
Account Number,Invoice Date,Invoice Due Date,Invoice#,...
9700001001,10/06/2026,12/15/2026,100001  -AAAAAB,00,0001,DOE JANE,OP,000000000001001,2-in x 8-in board,10,PC,$13.69,$136.90,...
9700001001,...,SALES TAX,1,EA,$9.58,$9.58,...
9700001002,11/02/2026,12/15/2026,100002  -AAAAAC,,0001,ROE RICHARD,OP,000000000002002,White 5-in light,1,EA,$27.60,$27.60,...
```

Steps in the browser: upload the file, open **Account links** and link account `...1001` to job `5001` and mark `...1002` as GL only, then on **Invoices** give the first invoice cost code `03.10` and the second account `6000`, then on **Pay** pick due date `12/15/2026`, then **Export**.

Output workbook (payment date 11/12/2026, default settings):

| Sheet | Invoice Number | Key fields |
| --- | --- | --- |
| Vendor Invoice | `500112152026` | Vendor `VENDOR01`, Purchase Amount `146.48`, Status `Manual Payment`, Net Due `12/15/2026`, Memo `5001 Example Job One due 12/15/2026` |
| Distribution Line | `500112152026` | Project Cost, Profit Center `5001`, Cost Code `03.10`, Cost Type `Material`, Cost Account `5000`, `1001 2-in x 8-in board`, `146.48` |
| Payment | `500112152026` | Cash Account `1000`, Electronic Funds Transfer, Transaction Number `Lowes 5001 1001` |
| Vendor Invoice | `100212152026` | Purchase Amount `29.53`, Memo `Misc due 12/15/2026` |
| Distribution Line | `100212152026` | General Ledger Only, Cost Account `6000`, `2002 White 5-in light`, `29.53` |

The invoice number is the job number (or last four digits of the account) plus the due date.

## Tests

```bash
python -m unittest discover -s app/tests -t app
```

## Limitations

- Built around one real-world workflow. The sheet and column names follow a Vendor Invoice import layout, and other systems need changes in `app/export_vendor_invoice.py`.
- Tax is treated as part of the purchase amount (a non-taxable tax authority such as the example `EXEMPT`, taxable `Yes`), which is a choice for that workflow.
- No authentication, single user, files on local disk.
- `.xlsx` uploads are rejected on purpose. Use the `.xls` or CSV export.

## Credits / Third-party

This repo is MIT. It imports or references the projects below but contains
none of their code: nothing is vendored or copied. Python packages are
installed by `pip` from `requirements.txt`, and the base image is pulled when
you build.

| Project | How it is used | License |
| --- | --- | --- |
| [openpyxl](https://foss.heptapod.net/openpyxl/openpyxl) | Reads and writes the import workbook (`pip` dependency) | MIT |
| [et_xmlfile](https://foss.heptapod.net/openpyxl/et_xmlfile) | Installed by `pip` as openpyxl's dependency | MIT |
| [xlrd](https://github.com/python-excel/xlrd) | Reads Lowe's `.xls` exports (`pip` dependency) | BSD 3-clause, with earlier portions under a BSD-style license (see its LICENSE) |
| [Python](https://www.python.org/) via the Docker image [`python:3.12-alpine`](https://hub.docker.com/_/python) | Optional runtime in the `Dockerfile`; pulled at build time, not included here | Python is under the [PSF License](https://docs.python.org/3/license.html). The Alpine Linux layer holds separately licensed packages such as musl (MIT) and BusyBox (GPL-2.0), pulled by Docker, not redistributed here |

Trademarks and compatibility:

- Lowe's is a trademark of its owner. This project only reads the invoice
  export format and is not affiliated with or endorsed by Lowe's.
- ProContractor is a trademark of Trimble Inc. The workbook layout is meant
  to be compatible with its Vendor Invoice import. This project is not
  affiliated with or endorsed by Trimble, and ships no Trimble template or
  documentation. `make_template.py` writes a header-only workbook with
  column names only.

Licenses were checked against each package's PyPI metadata and installed
license files.

## License

MIT. See [LICENSE](LICENSE).
