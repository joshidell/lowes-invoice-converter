"""Parse a Lowe's invoice export and resolve account links and line coding.

The CSV has an account number and no project name. Projects are stored
separately and applied here. An optional master account (MASTER_ACCOUNT_LAST4)
is always General Ledger Only, and an optional miscellaneous account
(MISC_ACCOUNT_LAST4) defaults to General Ledger Only.
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

CENT = Decimal("0.01")
PROJECT_COST = "Project Cost"
GL_ONLY = "General Ledger Only"
MATERIAL = "Material"


def _env(name: str, default: str) -> str:
    value = os.environ.get(name)
    return value.strip() if value not in (None, "") else default


# Defaults for the import workbook. Override them with environment variables
# (see .env.example) so they match your own chart of accounts. These defaults
# are neutral examples, not real codes from any accounting system.
PROJECT_COST_ACCOUNT = _env("PROJECT_COST_ACCOUNT", "5000")
DIVISION = _env("DIVISION", "DIV01")
COMPANY = _env("COMPANY", "CO01")
SALES_TAX_AUTHORITY = _env("SALES_TAX_AUTHORITY", "EXEMPT")
TAXABLE = _env("TAXABLE", "Yes")
VENDOR = _env("VENDOR_ID", "VENDOR01")
PAYMENT_TERMS = _env("PAYMENT_TERMS", "NET30")
INVOICE_STATUS = "Open"
COMPENSATION = _env("COMPENSATION", "None")
# Optional last four digits of a company master account and of a miscellaneous
# account. The master account is always general-ledger only. The miscellaneous
# account defaults to general ledger, and a project can still be chosen on
# the Account links page. Leave both empty if you do not use them.
MISC_LAST4 = _env("MISC_ACCOUNT_LAST4", "")
MASTER_LAST4 = _env("MASTER_ACCOUNT_LAST4", "")
FORCED_GL = frozenset({MASTER_LAST4} if MASTER_LAST4 else ())

# Optional starting list of accounts. Accounts found in an uploaded export are
# added automatically and can be linked to projects on the Account links page.
SEED_ACCOUNTS: list[dict[str, Any]] = []


def parse_money(value: Any) -> Decimal | None:
    if value is None:
        return None
    text = str(value).strip().replace("$", "").replace(",", "").replace(" ", "")
    if not text:
        return None
    negative = text.startswith("(") and text.endswith(")")
    if negative:
        text = text[1:-1]
    if not text:
        return None
    return -Decimal(text) if negative else Decimal(text)


def money_text(value: Decimal) -> str:
    return f"{value.quantize(CENT, rounding=ROUND_HALF_UP):.2f}"


def allocate_tax(lines: list[dict[str, Any]], tax: Decimal) -> None:
    """Spread the invoice tax across the items so each amount includes its share.

    The last item takes the leftover cent so the amounts add up to the
    subtotal plus tax. The pre-tax extended price is left unchanged.
    """
    merchandise = [line for line in lines if line.get("kind") == "merchandise"]
    if not merchandise:
        return
    subtotal = sum((parse_money(line.get("extended")) or Decimal("0") for line in merchandise), Decimal("0"))
    remaining = tax
    for index, line in enumerate(merchandise):
        extended = parse_money(line.get("extended")) or Decimal("0")
        if index == len(merchandise) - 1 or subtotal == 0:
            share = remaining
        else:
            share = (tax * extended / subtotal).quantize(CENT, rounding=ROUND_HALF_UP)
            remaining -= share
        line["with_tax"] = money_text(extended + share)


def last4(account: str) -> str:
    digits = re.sub(r"\D", "", account or "")
    return digits[-4:].zfill(4) if digits else ""


def import_invoice_number(raw: str) -> str:
    """ProContractor allows 20 alphanumeric characters. Spaces and dashes are dropped."""
    cleaned = re.sub(r"[^A-Za-z0-9]", "", raw or "")
    return cleaned[:20]


def _blank(value: Any) -> str:
    return (value or "").strip()


def is_totals_row(row: dict[str, str]) -> bool:
    """A totals row has the invoice money and no SKU or description.

    Some item rows also carry a dollar amount in Sub. Those stay line items.
    """
    if _blank(row.get("SKU")) or _blank(row.get("SkuDesc")):
        return False
    return parse_money(row.get("Sub")) is not None


def line_kind(description: str, extended: Decimal) -> str:
    desc = description.strip().upper()
    if desc == "SALES TAX":
        return "tax"
    if desc.startswith("PROMOTIONAL DISCOUNT") and extended == 0:
        return "promo"
    return "merchandise"


COLUMNS = [
    "Account Number", "Invoice Date", "Invoice Due Date", "Invoice#", "PO#", "Store",
    "Buyer Name", "Status", "SKU", "SkuDesc", "Quantity", "Unit", "Price", "Ex Price",
    "Sub", "Tax", "Total Invoice", "Adjustments", "Payments Applied", "Total Amount Outstanding",
]


def split_lowes_line(line: str) -> dict[str, str]:
    """Split one export row. Descriptions are not quoted, and some contain commas.

    The quantity and unit mark the end of the description. Totals rows have no
    quantity, so everything after the SKU stays in the money columns.
    """
    parts = [part.strip() for part in line.rstrip("\r\n").split(",")]
    while len(parts) > 20 and parts[-1] == "":
        parts.pop()
    prefix, rest = parts[:9], parts[9:]
    split_at = None
    for index in range(max(len(rest) - 1, 0)):
        if re.fullmatch(r"-?\d+(?:\.\d+)?", rest[index]) and re.fullmatch(r"[A-Za-z]{1,6}", rest[index + 1]):
            split_at = index
            break
    if split_at is None:
        fields = prefix + rest
    else:
        description = ", ".join(piece for piece in rest[:split_at] if piece != "")
        fields = prefix + [description] + rest[split_at:]
    if len(fields) < 20:
        fields.extend([""] * (20 - len(fields)))
    return dict(zip(COLUMNS, fields[:20]))


def xls_to_csv(data: bytes) -> str:
    """Turn a Lowe's .xls export into the CSV text the parser already reads.

    The spreadsheet keeps commas inside the description cell, so the CSV is
    written with quotes around any field that needs them.
    """
    import xlrd

    try:
        book = xlrd.open_workbook(file_contents=data)
    except xlrd.XLRDError as exc:
        raise ValueError("That file does not look like a Lowe's invoice export") from exc
    sheet = book.sheet_by_index(0)
    header_row = None
    for index in range(min(sheet.nrows, 15)):
        values = [str(sheet.cell_value(index, col)).strip() for col in range(sheet.ncols)]
        if "Account Number" in values:
            header_row = index
            break
    if header_row is None:
        raise ValueError("That file does not look like a Lowe's invoice export")
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    for index in range(header_row, sheet.nrows):
        values = [str(sheet.cell_value(index, col)).strip() for col in range(sheet.ncols)]
        if not any(values):
            continue
        writer.writerow(values)
    return buffer.getvalue()


def _quoted_rows(text: str) -> list[dict[str, str]]:
    reader = csv.reader(io.StringIO(text))
    header = next(reader, None)
    if not header or "Account Number" not in header:
        raise ValueError("That file does not look like a Lowe's invoice export")
    rows = []
    for parts in reader:
        if not any(part.strip() for part in parts):
            continue
        if len(parts) < len(COLUMNS):
            parts = parts + [""] * (len(COLUMNS) - len(parts))
        rows.append(dict(zip(COLUMNS, [part.strip() for part in parts[:20]])))
    return rows


def load_invoices(path: str) -> list[dict[str, Any]]:
    with open(path, encoding="utf-8-sig", newline="") as handle:
        text = handle.read()
    if not text.splitlines() or "Account Number" not in text.splitlines()[0]:
        raise ValueError("That file does not look like a Lowe's invoice export")
    if '"' in text:
        rows = _quoted_rows(text)
    else:
        rows = [split_lowes_line(line) for line in text.splitlines()[1:] if line.strip()]
    groups: dict[tuple[str, str], list[dict[str, str]]] = {}
    order: list[tuple[str, str]] = []
    for row in rows:
        if not any(_blank(v) for v in row.values()):
            continue
        key = (_blank(row.get("Account Number")), _blank(row.get("Invoice#")))
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(row)

    invoices: list[dict[str, Any]] = []
    for account, number in order:
        invoices.append(_invoice(account, number, groups[(account, number)]))
    invoices.sort(key=lambda item: (_date_key(item["date"]), item["number"]), reverse=True)
    return invoices


def _date_key(value: str) -> tuple[int, int, int]:
    parts = value.split("/")
    if len(parts) != 3:
        return (0, 0, 0)
    month, day, year = (int(part) for part in parts)
    return (year, month, day)


def _invoice(account: str, number: str, rows: list[dict[str, str]]) -> dict[str, Any]:
    totals = [row for row in rows if is_totals_row(row)]
    total_row = totals[-1] if totals else {}
    first = rows[0]
    lines = []
    index = 0
    for row in rows:
        if is_totals_row(row):
            continue
        description = _blank(row.get("SkuDesc"))
        extended = parse_money(row.get("Ex Price")) or Decimal("0")
        kind = line_kind(description, extended)
        item = {
            "sku": _blank(row.get("SKU")).lstrip("0") or _blank(row.get("SKU")),
            "description": description,
            "quantity": _blank(row.get("Quantity")),
            "unit": _blank(row.get("Unit")),
            "unit_price": money_text(parse_money(row.get("Price")) or Decimal("0")),
            "extended": money_text(extended),
            "kind": kind,
        }
        if kind == "merchandise":
            item["index"] = index
            index += 1
        lines.append(item)
    subtotal = parse_money(total_row.get("Sub")) or Decimal("0")
    tax = parse_money(total_row.get("Tax")) or Decimal("0")
    allocate_tax(lines, tax)
    total = parse_money(total_row.get("Total Invoice")) or Decimal("0")
    adjustments = parse_money(total_row.get("Adjustments")) or Decimal("0")
    payments = parse_money(total_row.get("Payments Applied")) or Decimal("0")
    outstanding = parse_money(total_row.get("Total Amount Outstanding")) or Decimal("0")
    return {
        "account": account,
        "last4": last4(account),
        "number": number,
        "import_number": import_invoice_number(number),
        "date": _blank(first.get("Invoice Date")) or _blank(total_row.get("Invoice Date")),
        "due": _blank(first.get("Invoice Due Date")) or _blank(total_row.get("Invoice Due Date")),
        "po": _blank(first.get("PO#")),
        "store": _blank(first.get("Store")),
        "buyer": _blank(first.get("Buyer Name")),
        "status": _blank(first.get("Status")),
        "subtotal": money_text(subtotal),
        "tax": money_text(tax),
        "total": money_text(total),
        "adjustments": money_text(adjustments),
        "discount": money_text(-adjustments),
        "payments": money_text(payments),
        "outstanding": money_text(outstanding),
        "lines": lines,
    }


def clean_account(row: dict[str, Any]) -> dict[str, Any] | None:
    number = last4(str(row.get("last4") or row.get("account") or ""))
    if len(number) != 4:
        return None
    forced = number in FORCED_GL
    gl_only = forced or bool(row.get("gl_only"))
    return {
        "last4": number,
        "label": str(row.get("label") or "").strip(),
        "job_number": "" if gl_only else re.sub(r"\D", "", str(row.get("job_number") or "")),
        "gl_only": gl_only,
        "forced_gl": forced,
        "account_numbers": [str(n) for n in (row.get("account_numbers") or []) if str(n).strip()],
    }


def default_accounts() -> list[dict[str, Any]]:
    return [clean_account(dict(item, account_numbers=[])) for item in SEED_ACCOUNTS]


def load_accounts(path: str) -> list[dict[str, Any]]:
    if not os.path.isfile(path):
        return default_accounts()
    with open(path, encoding="utf-8") as handle:
        payload = json.load(handle)
    rows = payload.get("accounts") if isinstance(payload, dict) else payload
    cleaned = [item for row in (rows or []) if (item := clean_account(row))]
    return cleaned or default_accounts()


def save_accounts(path: str, accounts: list[dict[str, Any]]) -> None:
    stored = []
    for row in accounts:
        cleaned = clean_account(row)
        if not cleaned:
            continue
        cleaned.pop("forced_gl", None)
        stored.append(cleaned)
    _atomic_json(path, {"accounts": stored})


def due_dates(rows: list[dict[str, Any]]) -> list[str]:
    found = {str(row.get("due") or "") for row in rows}
    found.discard("")
    return sorted(found, key=_date_key)


def select_due(rows: list[dict[str, Any]], due: str) -> list[dict[str, Any]]:
    return [row for row in rows if str(row.get("due") or "") == due]


def merge_accounts(saved: list[dict[str, Any]], invoices: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_last4 = {row["last4"]: dict(row) for row in saved}
    for invoice in invoices:
        row = by_last4.get(invoice["last4"])
        if row is None:
            row = clean_account({
                "last4": invoice["last4"],
                "label": "",
                "job_number": "",
                "gl_only": bool(MISC_LAST4) and invoice["last4"] == MISC_LAST4,
                "account_numbers": [],
            })
            by_last4[invoice["last4"]] = row
        if invoice["account"] and invoice["account"] not in row["account_numbers"]:
            row["account_numbers"] = row["account_numbers"] + [invoice["account"]]
    rows = [clean_account(row) for row in by_last4.values()]
    rows.sort(key=lambda row: (0 if _unlinked(row) else 1, row["last4"]))
    return rows


def _unlinked(row: dict[str, Any]) -> bool:
    return not row.get("gl_only") and not str(row.get("job_number") or "").strip()


def account_for(accounts: list[dict[str, Any]], last4_value: str) -> dict[str, Any]:
    for row in accounts:
        if row["last4"] == last4_value:
            return row
    return {"last4": last4_value, "label": "", "job_number": "", "gl_only": False, "account_numbers": []}


def empty_coding() -> dict[str, Any]:
    return {"lines": {}, "invoices": {}}


def load_coding(path: str) -> dict[str, Any]:
    if not os.path.isfile(path):
        return empty_coding()
    with open(path, encoding="utf-8") as handle:
        payload = json.load(handle)
    if not isinstance(payload, dict):
        return empty_coding()
    lines = payload.get("lines") if isinstance(payload.get("lines"), dict) else {}
    invoices_map = payload.get("invoices") if isinstance(payload.get("invoices"), dict) else {}
    return {"lines": lines, "invoices": invoices_map}


def save_coding(path: str, coding: dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    payload = {
        "lines": coding.get("lines") or {},
        "invoices": coding.get("invoices") or {},
    }
    _atomic_json(path, payload)


def _atomic_json(path: str, payload: Any) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    temporary = path + ".tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)


def coding_key(account: str, number: str, index: int) -> str:
    return f"{account}|{number}|{index}"


def _stored_line(coding: dict[str, Any], invoice: dict[str, Any], index: int) -> dict[str, Any]:
    lines = coding.get("lines")
    source = lines if isinstance(lines, dict) else coding
    found = source.get(coding_key(invoice["account"], invoice["number"], index))
    return found if isinstance(found, dict) else {}


def _stored_invoice(coding: dict[str, Any], invoice: dict[str, Any]) -> dict[str, Any]:
    invoices_map = coding.get("invoices")
    if not isinstance(invoices_map, dict):
        return {}
    found = invoices_map.get(invoice_id(invoice))
    return found if isinstance(found, dict) else {}


def _forced_gl(account: dict[str, Any]) -> bool:
    return bool(account.get("forced_gl"))


def _stays_general_ledger(account: dict[str, Any], chosen: dict[str, Any]) -> bool:
    """General ledger is the miscellaneous default, unless a project was chosen."""
    if _forced_gl(account) or chosen.get("type_override") == GL_ONLY:
        return True
    if account.get("gl_only") and not chosen.get("job_overridden"):
        return True
    return False


def effective_line(
    invoice: dict[str, Any],
    line: dict[str, Any],
    account: dict[str, Any],
    coding: dict[str, Any],
) -> dict[str, Any]:
    """Item override, then the invoice code, then the account's project."""
    stored = _stored_line(coding, invoice, line["index"])
    header = _stored_invoice(coding, invoice)
    follows = not stored
    chosen = header if follows else stored
    account_job = "" if account.get("gl_only") else str(account.get("job_number") or "").strip()
    if _stays_general_ledger(account, chosen):
        gl_account = str(chosen.get("gl_account") or "").strip()
        coded = _gl_line(gl_account, locked=_forced_gl(account))
    else:
        if chosen.get("job_overridden"):
            job = str(chosen.get("job") or "").strip()
        elif follows and header.get("job"):
            job = str(header.get("job") or "").strip()
        else:
            job = account_job
        cost_code = str(chosen.get("cost_code") or "").strip()
        coded = {
            "transaction_type": PROJECT_COST,
            "locked_gl_only": False,
            "job": job,
            "cost_code": cost_code,
            "cost_type": MATERIAL,
            "gl_account": PROJECT_COST_ACCOUNT,
            "ready": bool(job and cost_code),
            "reason": _project_reason(job, cost_code),
        }
    coded["follows_invoice"] = follows
    return coded


def invoice_choice(invoice: dict[str, Any], account: dict[str, Any], coding: dict[str, Any]) -> dict[str, Any]:
    header = _stored_invoice(coding, invoice)
    if _stays_general_ledger(account, header):
        gl_account = str(header.get("gl_account") or "").strip()
        choice = _gl_line(gl_account, locked=_forced_gl(account))
    else:
        job = str(header.get("job") or "").strip() or str(account.get("job_number") or "").strip()
        cost_code = str(header.get("cost_code") or "").strip()
        choice = {
            "transaction_type": PROJECT_COST,
            "locked_gl_only": False,
            "job": job,
            "cost_code": cost_code,
            "cost_type": MATERIAL,
            "gl_account": PROJECT_COST_ACCOUNT,
            "ready": bool(job and cost_code),
            "reason": _project_reason(job, cost_code),
        }
    return choice


def _gl_line(gl_account: str, locked: bool) -> dict[str, Any]:
    return {
        "transaction_type": GL_ONLY,
        "locked_gl_only": locked,
        "job": "",
        "cost_code": "",
        "cost_type": "",
        "gl_account": gl_account,
        "ready": bool(gl_account),
        "reason": "" if gl_account else "Pick a general-ledger account",
    }


def _project_reason(job: str, cost_code: str) -> str:
    missing = []
    if not job:
        missing.append("a project")
    if not cost_code:
        missing.append("a cost code")
    if not missing:
        return ""
    return "Needs " + " and ".join(missing)


def merchandise_lines(invoice: dict[str, Any]) -> list[dict[str, Any]]:
    return [line for line in invoice["lines"] if line["kind"] == "merchandise"]


def tie_out_reasons(invoice: dict[str, Any]) -> list[str]:
    subtotal = parse_money(invoice["subtotal"]) or Decimal("0")
    tax = parse_money(invoice["tax"]) or Decimal("0")
    total = parse_money(invoice["total"]) or Decimal("0")
    adjustments = parse_money(invoice["adjustments"]) or Decimal("0")
    payments = parse_money(invoice["payments"]) or Decimal("0")
    outstanding = parse_money(invoice["outstanding"]) or Decimal("0")
    reasons = []
    merchandise = merchandise_lines(invoice)
    extended = sum((parse_money(line["extended"]) or Decimal("0")) for line in merchandise)
    if extended.quantize(CENT) != subtotal.quantize(CENT):
        reasons.append("Item amounts do not add up to the subtotal")
    if (subtotal + tax).quantize(CENT) != total.quantize(CENT):
        reasons.append("Subtotal plus tax does not equal the invoice total")
    if (total + adjustments - payments).quantize(CENT) != outstanding.quantize(CENT):
        reasons.append("The total, adjustments, and payments do not equal the amount outstanding")
    if payments != 0:
        reasons.append("This invoice has a payment, and the import has nowhere to put it")
    if not merchandise:
        reasons.append("This invoice has no item lines")
    if not invoice["import_number"]:
        reasons.append("The invoice number has no letters or digits ProContractor can store")
    return reasons


def display_invoice(
    invoice: dict[str, Any],
    accounts: list[dict[str, Any]],
    coding: dict[str, Any],
    job_names: dict[str, str] | None = None,
) -> dict[str, Any]:
    account = account_for(accounts, invoice["last4"])
    names = job_names or {}
    choice = invoice_choice(invoice, account, coding)
    lines = []
    reasons = tie_out_reasons(invoice)
    for line in merchandise_lines(invoice):
        coded = effective_line(invoice, line, account, coding)
        if coded["reason"]:
            reasons.append(f"Line {line['index'] + 1}: {coded['reason']}")
        lines.append({**line, **coded})
    job_number = choice["job"]
    ready = not reasons
    return {
        **{key: invoice[key] for key in (
            "account", "last4", "number", "import_number", "date", "due", "po",
            "store", "buyer", "status", "subtotal", "tax", "total", "adjustments",
            "discount", "payments", "outstanding",
        )},
        "id": invoice_id(invoice),
        "label": account.get("label") or "",
        "gl_only": bool(account.get("gl_only")),
        "locked_gl_only": bool(choice.get("locked_gl_only")),
        "job_number": job_number,
        "job_name": names.get(job_number, ""),
        "code": choice["gl_account"] if choice["transaction_type"] == GL_ONLY else choice["cost_code"],
        "transaction_type": choice["transaction_type"],
        "ready": ready,
        "reasons": reasons,
        "lines": lines,
    }


def pay_summary(views: list[dict[str, Any]]) -> dict[str, Any]:
    """Group what Lowe's will be paid by the account the invoices were charged to."""
    groups: dict[str, dict[str, Any]] = {}
    grand = Decimal("0")
    for view in views:
        group = groups.setdefault(view["last4"], {
            "last4": view["last4"],
            "account": view["account"],
            "label": view["label"],
            "job_number": view["job_number"],
            "job_name": view["job_name"],
            "gl_only": view["gl_only"],
            "count": 0,
            "subtotal": Decimal("0"),
            "tax": Decimal("0"),
            "adjustments": Decimal("0"),
            "outstanding": Decimal("0"),
            "split": False,
            "invoices": [],
        })
        group["count"] += 1
        group["subtotal"] += parse_money(view["subtotal"]) or Decimal("0")
        group["tax"] += parse_money(view["tax"]) or Decimal("0")
        group["adjustments"] += parse_money(view["adjustments"]) or Decimal("0")
        amount = parse_money(view["outstanding"]) or Decimal("0")
        group["outstanding"] += amount
        grand += amount
        group["invoices"].append({
            "number": view["number"],
            "date": view["date"],
            "outstanding": view["outstanding"],
        })
        for line in view["lines"]:
            if line.get("job") and view["job_number"] and line["job"] != view["job_number"]:
                group["split"] = True
    ordered = sorted(groups.values(), key=_pay_group_key)
    for group in ordered:
        group["invoices"].sort(key=lambda item: (_date_key(item["date"]), item["number"]))
        for key in ("subtotal", "tax", "adjustments", "outstanding"):
            group[key] = money_text(group[key])
    return {"groups": ordered, "outstanding": money_text(grand), "invoices": len(views)}


def _pay_group_key(group: dict[str, Any]) -> tuple:
    number = str(group.get("job_number") or "").strip()
    if group.get("gl_only") or not number:
        return (1, str(group.get("label") or group.get("last4") or ""))
    return (0, number.zfill(8))


def invoice_id(invoice: dict[str, Any]) -> str:
    return f"{invoice['account']}|{invoice['number']}"


def find_invoice(invoices: list[dict[str, Any]], invoice_key: str) -> dict[str, Any] | None:
    for invoice in invoices:
        if invoice_id(invoice) == invoice_key:
            return invoice
    return None
