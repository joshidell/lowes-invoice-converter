"""Fill a copy of the ProContractor Vendor Invoice import template.

Field rules are the Vendor Invoice chapter of the ProContractor Import Guide
(12/7/2020), pages 155–163:

- Yellow fields are required. Gray fields are required only for some
  transaction types. Every value is written as Excel text.
- These invoices are not purchase orders or subcontracts, so the Distribution
  Line sheet is required and the purchase-order sheets stay empty.
- Detail rows link to the invoice by Vendor and Invoice Number. Both sides
  use the same values, and the purchase-order columns stay blank.
- Invoice Number is at most 20 letters and digits. The vendor id is at most
  8 letters or digits (VENDOR_ID).
- A Project Cost line needs a profit center, cost code, and cost type.
  PROJECT_COST_ACCOUNT is a project-cost account. A General Ledger Only line
  leaves those three blank and uses the account the user picked.
- The cost account's transaction type has to match the line. The project-cost
  account is Project Cost. A general-ledger line uses the selected account.
- A non-taxable sales tax authority (SALES_TAX_AUTHORITY, example EXEMPT)
  with Taxable Yes matches the entry screen. Because it is non-taxable, so the Lowe's tax is included in the purchase amount and the
  tax amount on the invoice and on every line is 0. The import requires those
  tax amounts to match. The purchase amount is the amount still outstanding
  on the pay screen, after Lowe's adjustments. The unit of measure is left
  blank because Lowe's units are not ProContractor units.
- Status is Manual Payment. Each project invoice gets one Payment row from
  the cash account (CASH_ACCOUNT). Payment type is Electronic Funds Transfer.
  The payment transaction type is Checking, so the cash account is expected
  to be a checking account. The posting date is the date chosen in the app.
- A non-zero payment already on the Lowe's invoice stops the export. That is
  a payment Lowe's applied, not the payment recorded here.
"""

from __future__ import annotations

import os
import re
import shutil
import tempfile
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))

import openpyxl  # noqa: E402

from invoices import (  # noqa: E402
    COMPANY,
    COMPENSATION,
    DIVISION,
    GL_ONLY,
    PAYMENT_TERMS,
    PROJECT_COST,
    SALES_TAX_AUTHORITY,
    TAXABLE,
    VENDOR,
    display_invoice,
    import_invoice_number,
    money_text,
    parse_money,
)

TEXT = "@"
MANUAL_PAYMENT = "Manual Payment"
PAYMENT_TYPE = "Electronic Funds Transfer"
PAYMENT_ACCOUNT_TYPE = "Checking"
CASH_ACCOUNT = os.environ.get("CASH_ACCOUNT", "").strip() or "1000"
PAYMENT_FIELDS = (
    "Vendor",
    "Invoice Number",
    "Payment Company",
    "Cash Account",
    "Payment Type",
    "Payment Posting Date",
)
HEADER_FIELDS = (
    "Vendor",
    "Invoice Number",
    "Purchase Amount",
    "Tax Amount",
    "Invoice Status",
    "Control Company",
    "Invoice Date",
    "Posting Date",
    "Payment Terms",
    "Net Due Date",
    "Discount Amount",
    "Discount Due Date",
    "Memo",
    "Vendor Compensation Report Type",
    "External ID",
)
LINE_FIELDS = (
    "Vendor",
    "Invoice Number",
    "Line Number",
    "Transaction Type",
    "Distribution Company",
    "Profit Center",
    "Cost Code",
    "Cost Type",
    "Division",
    "Cost Account",
    "Sales Tax Authority",
    "Taxable",
    "Quantity",
    "Unit of Measure",
    "Description",
    "Purchase Amount",
    "Tax Amount",
)


def default_template() -> str:
    """Template workbook: TEMPLATE, else template/ next to this file, else a built header-only one."""
    chosen = os.environ.get("TEMPLATE", "").strip()
    if chosen:
        return chosen
    bundled = os.path.join(HERE, "template", "Vendor Invoice Import Template.xlsx")
    if os.path.isfile(bundled):
        return bundled
    fallback = os.path.join(tempfile.gettempdir(), "lowes-invoice-converter-template.xlsx")
    if not os.path.isfile(fallback):
        import make_template

        make_template.build(fallback)
    return fallback


def thursday_before_the_fifteenth(today: date | None = None) -> date:
    """The Thursday before the 15th of this month. If the 15th is Thursday, the week before."""
    current = today or date.today()
    fifteenth = date(current.year, current.month, 15)
    days = (fifteenth.weekday() - 3) % 7
    if days == 0:
        days = 7
    return fifteenth - timedelta(days=days)


def _parse_payment_date(raw: str) -> date | None:
    text = str(raw or "").strip()
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
            year, month, day = (int(part) for part in text.split("-"))
            return date(year, month, day)
        parts = text.split("/")
        if len(parts) == 3 and all(part.isdigit() for part in parts):
            month, day, year = (int(part) for part in parts)
            return date(year, month, day)
    except ValueError:
        return None
    return None


def payment_posting_date(raw: str | None = None, today: date | None = None) -> str:
    chosen = _parse_payment_date(str(raw or ""))
    if chosen is None:
        chosen = thursday_before_the_fifteenth(today)
    return f"{chosen.month}/{chosen.day}/{chosen.year}"


def export_workbook(
    invoices: list[dict[str, Any]],
    accounts: list[dict[str, Any]],
    coding: dict[str, Any],
    dest: str,
    template: str | None = None,
    settings: dict[str, str] | None = None,
    payment_date: str | None = None,
) -> dict[str, Any]:
    """Copy the template to dest and fill ready invoices. The template is not modified."""
    options = {
        "vendor": VENDOR,
        "payment_terms": PAYMENT_TERMS,
        "invoice_status": MANUAL_PAYMENT,
        "company": COMPANY,
        "compensation": COMPENSATION,
        "cash_account": CASH_ACCOUNT,
    }
    if settings:
        options.update({key: value for key, value in settings.items() if value})
    options["invoice_status"] = MANUAL_PAYMENT
    if not str(options.get("cash_account") or "").strip():
        options["cash_account"] = CASH_ACCOUNT
    posted = payment_posting_date(payment_date)
    problems = []
    if len(options["vendor"]) > 8 or not options["vendor"].isalnum():
        problems.append("Vendor must be at most 8 letters or digits")
    views = [display_invoice(invoice, accounts, coding) for invoice in invoices]
    collisions = _import_collisions(views)
    ready = []
    skipped = []
    for view in views:
        reasons = list(view["reasons"])
        if view["import_number"] in collisions:
            reasons.append("Two invoices shorten to the same ProContractor invoice number")
        payment = next((reason for reason in reasons if "payment" in reason), "")
        if payment:
            problems.append(f"{view['number']}: {payment}")
        if reasons:
            skipped.append({"number": view["number"], "account": view["last4"], "reasons": reasons})
        else:
            ready.append(view)
    if problems:
        return {"ok": False, "error": problems[0], "problems": problems, "written": [], "skipped": skipped}
    if not ready:
        return {
            "ok": False,
            "error": "No invoice is ready. Link each account to a project and code every line.",
            "written": [],
            "skipped": skipped,
        }

    source = template or default_template()
    os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
    shutil.copy(source, dest)
    book = openpyxl.load_workbook(dest)
    header = book["Vendor Invoice"]
    lines = book["Distribution Line"]
    payments = book["Payment"]
    header_cols = _columns(header)
    line_cols = _columns(lines)
    payment_cols = _columns(payments)
    missing = [name for name in HEADER_FIELDS if name not in header_cols]
    missing += [name for name in LINE_FIELDS if name not in line_cols]
    missing += [name for name in PAYMENT_FIELDS if name not in payment_cols]
    if missing:
        book.close()
        os.remove(dest)
        return {"ok": False, "error": "Template is missing " + ", ".join(missing), "written": [], "skipped": skipped}

    header_row = 2
    line_row = 2
    payment_row = 2
    written = []
    for view in _payment_batches(ready):
        _write(header, header_row, header_cols, _header_values(view, options, posted))
        header_row += 1
        for line in view["lines"]:
            _write(lines, line_row, line_cols, _line_values(view, line, options))
            line_row += 1
        _write(payments, payment_row, payment_cols, _payment_values(view, options, posted))
        payment_row += 1
        written.append({
            "number": view["import_number"],
            "import_number": view["import_number"],
            "project": view.get("job_number") or view.get("last4") or "",
            "lines": len(view["lines"]),
        })
    _unfreeze(book)
    book.save(dest)
    book.close()
    return {"ok": True, "path": dest, "written": written, "skipped": skipped}


def _payment_number(view: dict[str, Any]) -> str:
    """One ProContractor invoice per Lowe's account payment, named for the project and due date."""
    due = re.sub(r"\D", "", str(view.get("due") or ""))
    project = str(view.get("job_number") or "")
    if project and not view.get("gl_only") and view.get("transaction_type") != GL_ONLY:
        base = project + due
    else:
        base = str(view.get("last4") or "") + due
    return import_invoice_number(base)


def _payment_batches(views: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Roll every Lowe's invoice for one account into one vendor invoice.

    The header total is what gets paid on the Lowe's site for that project.
    Each item stays a distribution line, tied to that one invoice number.
    A second project is another invoice in the same workbook.
    """
    groups: dict[str, list[dict[str, Any]]] = {}
    for view in views:
        groups.setdefault(view["last4"], []).append(view)
    keys = sorted(groups, key=lambda last4: (groups[last4][0].get("job_number") or "9999", last4))
    batches = []
    for last4 in keys:
        members = groups[last4]
        first = members[0]
        lines = []
        for member in members:
            for copied in _payable_lines(member):
                copied["index"] = len(lines)
                lines.append(copied)
        charged = sum((parse_money(line.get("payable")) or Decimal("0") for line in lines), Decimal("0"))
        label = first.get("job_name") or first.get("label") or last4
        job = str(first.get("job_number") or "")
        who = label if not job or str(label).startswith(job) else f"{job} {label}".strip()
        header = dict(first)
        header.update({
            "import_number": _payment_number(first),
            "subtotal": money_text(charged),
            "tax": money_text(Decimal("0")),
            "discount": money_text(Decimal("0")),
            "buyer": "",
            "store": "",
            "po": "",
            "memo": f"{who} due {first['due']}",
            "lines": lines,
        })
        batches.append(header)
    return batches


def _payable_lines(view: dict[str, Any]) -> list[dict[str, Any]]:
    """Scale each item so the lines add up to the amount on the pay screen.

    That amount is what is still outstanding, tax included and Lowe's
    adjustments already taken off. The last item takes the leftover cent.
    """
    lines = [dict(line) for line in view["lines"]]
    owed = parse_money(view.get("outstanding")) or Decimal("0")
    bases = [parse_money(line.get("with_tax") or line.get("extended")) or Decimal("0") for line in lines]
    total = sum(bases, Decimal("0"))
    remaining = owed
    for index, line in enumerate(lines):
        if index == len(lines) - 1 or total == 0:
            share = remaining
        else:
            share = (owed * bases[index] / total).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            remaining -= share
        line["payable"] = money_text(share)
    return lines


def _import_collisions(views: list[dict[str, Any]]) -> set[str]:
    seen: dict[str, int] = {}
    for view in views:
        seen[view["import_number"]] = seen.get(view["import_number"], 0) + 1
    return {number for number, count in seen.items() if count > 1 and number}


def _columns(sheet) -> dict[str, int]:
    found = {}
    for cell in sheet[1]:
        if cell.value:
            found[str(cell.value).strip()] = cell.column
    return found


def _write(sheet, row: int, columns: dict[str, int], values: dict[str, str]) -> None:
    for name, value in values.items():
        cell = sheet.cell(row, columns[name], value)
        cell.number_format = TEXT
        cell.value = value


def _line_description(line: dict[str, Any]) -> str:
    """Item number, then the Lowe's description."""
    sku = str(line.get("sku") or "").strip()
    text = str(line.get("description") or "").strip()
    if sku and text:
        return f"{sku} {text}"
    return sku or text


def _header_values(view: dict[str, Any], options: dict[str, str], posted: str) -> dict[str, str]:
    memo = view.get("memo") or " ".join(
        part for part in (
            view["buyer"],
            f"store {view['store']}" if view["store"] else "",
            f"PO {view['po']}" if view["po"] else "",
            f"acct {view['last4']}",
        ) if part
    )
    return {
        "Vendor": options["vendor"],
        "Invoice Number": view["import_number"],
        "Purchase Amount": view["subtotal"],
        "Tax Amount": view["tax"],
        "Invoice Status": options["invoice_status"],
        "Control Company": options["company"],
        "Invoice Date": posted,
        "Posting Date": posted,
        "Payment Terms": options["payment_terms"],
        "Net Due Date": view["due"],
        "Discount Amount": view["discount"],
        "Discount Due Date": view["due"],
        "Memo": memo,
        "Vendor Compensation Report Type": options["compensation"],
        "External ID": "L" + view["last4"] + view["import_number"],
    }


def _account_digits(view: dict[str, Any]) -> str:
    """Last four digits of the Lowe's account. 9700001234 is 1234."""
    digits = re.sub(r"\D", "", str(view.get("account") or ""))
    if len(digits) >= 4:
        return digits[-4:]
    return str(view.get("last4") or "")


def _transaction_number(view: dict[str, Any]) -> str:
    """Payment id, such as Lowes 1001 5667. Without a project it is Lowes plus the last four."""
    digits = _account_digits(view)
    job = str(view.get("job_number") or "")
    project = bool(job) and not view.get("gl_only") and view.get("transaction_type") != GL_ONLY
    if project:
        return f"Lowes {job} {digits}".strip()
    return f"Lowes {digits}".strip() if digits else "Lowes misc"


def _payment_values(view: dict[str, Any], options: dict[str, str], posted: str) -> dict[str, str]:
    return {
        "Vendor": options["vendor"],
        "Invoice Number": view["import_number"],
        "Payment Company": options["company"],
        "Cash Account": options["cash_account"],
        "Payment Type": PAYMENT_TYPE,
        "Payment Posting Date": posted,
        "Transaction Number": _transaction_number(view),
        "Transaction Date": posted,
        "Transaction Type": PAYMENT_ACCOUNT_TYPE,
    }


def _line_values(view: dict[str, Any], line: dict[str, Any], options: dict[str, str]) -> dict[str, str]:
    project = line["transaction_type"] == PROJECT_COST
    return {
        "Vendor": options["vendor"],
        "Invoice Number": view["import_number"],
        "Line Number": str(line["index"] + 1),
        "Transaction Type": line["transaction_type"],
        "Distribution Company": options["company"],
        "Profit Center": line["job"] if project else "",
        "Cost Code": line["cost_code"] if project else "",
        "Cost Type": line["cost_type"] if project else "",
        "Division": DIVISION,
        "Cost Account": line["gl_account"],
        "Sales Tax Authority": SALES_TAX_AUTHORITY,
        "Taxable": TAXABLE,
        "Quantity": line["quantity"],
        "Unit of Measure": "",
        "Description": _line_description(line),
        "Purchase Amount": line.get("payable") or line.get("with_tax") or line["extended"],
        "Tax Amount": money_text(Decimal("0")),
    }


def _unfreeze(book) -> None:
    """Drop the template's frozen columns.

    Transaction Type is the first column after that freeze. A reader that
    starts at the unfrozen pane never sees it, and the import then says the
    field is required.
    """
    for sheet in book.worksheets:
        sheet.freeze_panes = None
        view = sheet.sheet_view
        if view.selection:
            keep = view.selection[0]
            keep.pane = "topLeft"
            view.selection = [keep]


def output_name(today: date | None = None, label: str = "", suffix: str = "") -> str:
    """File name for the workbook. Keeps the statement name, including dashes."""
    stamp = (today or date.today()).isoformat()
    cleaned = re.sub(r'[<>:"/\\|?*]', " ", str(label or ""))
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    parts = ["Vendor Invoices"]
    if cleaned:
        parts.append(cleaned)
    parts.append(stamp)
    return " ".join(parts) + ".xlsx"


# Imported so a caller can tell a general-ledger line from a project line
# without repeating the strings.
__all_types__ = (PROJECT_COST, GL_ONLY)
