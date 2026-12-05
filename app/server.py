"""Lowe's invoice reader.

Serves the invoice list, the account-to-project links, and the vendor-invoice
import workbook. Python standard library, plus openpyxl and xlrd.
"""

from __future__ import annotations

import json
import os
import re
import ssl
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote, unquote, urlparse

import export_vendor_invoice
import invoices
import job_lookup
import statements

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
VERSION = "1.0.0"


def _env(name: str, default: str) -> str:
    value = os.environ.get(name)
    return value if value not in (None, "") else default


CONFIG = {
    "host": _env("HOST", "127.0.0.1"),
    "port": int(_env("PORT", "8080")),
    "data_dir": os.path.abspath(_env("DATA_DIR", os.path.join(ROOT, "data"))),
    "out_dir": os.path.abspath(_env("OUT_DIR", os.path.join(ROOT, "out"))),
    "static_dir": os.path.abspath(_env("STATIC_DIR", os.path.join(HERE, "static"))),
    "template": os.path.abspath(_env("TEMPLATE", export_vendor_invoice.default_template())),
    "open_browser": _env("OPEN_BROWSER", ""),
}

_lock = threading.RLock()
_invoice_cache: dict[str, dict] = {}


def _accounts_path() -> str:
    return os.path.join(CONFIG["data_dir"], "accounts.json")


def _settings_path() -> str:
    return os.path.join(CONFIG["data_dir"], "settings.json")


def _ready() -> list[dict]:
    with _lock:
        return statements.ensure(CONFIG["data_dir"])


def _statement_from_header(handler: BaseHTTPRequestHandler) -> str:
    _ready()
    raw = (handler.headers.get("X-Statement") or "").strip()
    if not raw:
        raise ValueError("Open a statement first")
    if statements.get(CONFIG["data_dir"], raw) is None:
        raise ValueError("Unknown statement")
    return raw


def _paths(statement_id: str) -> dict[str, str]:
    return statements.paths(CONFIG["data_dir"], statement_id)


def _invoices(statement_id: str) -> list[dict]:
    csv_path = _paths(statement_id)["csv"]
    with _lock:
        mtime = os.path.getmtime(csv_path) if os.path.isfile(csv_path) else None
        cached = _invoice_cache.get(statement_id)
        if not cached or cached.get("mtime") != mtime:
            rows = invoices.load_invoices(csv_path) if mtime is not None else []
            _invoice_cache[statement_id] = {"mtime": mtime, "rows": rows}
        return list(_invoice_cache[statement_id]["rows"])


def _all_invoices() -> list[dict]:
    rows: list[dict] = []
    for record in _ready():
        rows.extend(_invoices(record["id"]))
    return rows


def _accounts() -> list[dict]:
    with _lock:
        return invoices.merge_accounts(invoices.load_accounts(_accounts_path()), _all_invoices())


def _coding(statement_id: str) -> dict:
    with _lock:
        return invoices.load_coding(_paths(statement_id)["coding"])


def _workflow(statement_id: str) -> dict:
    return statements.read_workflow(_paths(statement_id)["workflow"])


def _settings() -> dict[str, str]:
    defaults = {
        "vendor": invoices.VENDOR,
        "payment_terms": invoices.PAYMENT_TERMS,
        "invoice_status": invoices.INVOICE_STATUS,
        "company": invoices.COMPANY,
        "compensation": invoices.COMPENSATION,
        "cash_account": export_vendor_invoice.CASH_ACCOUNT,
    }
    if not os.path.isfile(_settings_path()):
        return defaults
    with open(_settings_path(), encoding="utf-8") as handle:
        stored = json.load(handle)
    for key, value in defaults.items():
        if not str(stored.get(key) or "").strip():
            stored[key] = value
    return {key: str(stored.get(key) or defaults[key]) for key in defaults}


def _views(statement_id: str) -> list[dict]:
    rows = _invoices(statement_id)
    accounts = _accounts()
    coding = _coding(statement_id)
    names = {}
    try:
        names = job_lookup.job_names()
    except Exception:
        names = {}
    return [invoices.display_invoice(row, accounts, coding, names) for row in rows]


def _read_body(handler: BaseHTTPRequestHandler) -> bytes:
    length = int(handler.headers.get("Content-Length") or "0")
    if length > 20_000_000:
        raise ValueError("Upload is too large")
    return handler.rfile.read(length) if length else b""


class Handler(BaseHTTPRequestHandler):
    server_version = "LowesInvoiceConverter/1.0"

    def log_message(self, fmt: str, *args) -> None:
        print("%s %s" % (self.address_string(), fmt % args), flush=True)

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        try:
            if path == "/api/health":
                self._json(self._health())
            elif path == "/api/statements":
                self._json({"statements": self._statement_list()})
            elif path == "/api/invoices":
                self._invoice_list()
            elif path.startswith("/api/invoices/"):
                self._one_invoice(unquote(path[len("/api/invoices/"):]))
            elif path == "/api/accounts":
                self._json({"accounts": _accounts()})
            elif path == "/api/jobs":
                self._json(_lookup_part("jobs"))
            elif path == "/api/cost-codes":
                self._json(_lookup_part("cost_codes"))
            elif path == "/api/gl-accounts":
                self._json(_lookup_part("gl_accounts"))
            elif path == "/api/settings":
                self._json(_settings())
            elif path == "/api/config":
                self._json(_public_config())
            elif path == "/api/summary":
                statement_id = _statement_from_header(self)
                due = _workflow(statement_id).get("due") or ""
                summary = invoices.pay_summary(invoices.select_due(_views(statement_id), due))
                summary["due"] = due
                self._json(summary)
            elif path == "/api/workflow":
                self._json(_workflow(_statement_from_header(self)))
            elif path.startswith("/api/export/file/"):
                self._download(unquote(path[len("/api/export/file/"):]))
            elif path == "/" or path.startswith("/static/"):
                self._static(path)
            else:
                self._json({"error": "Not found"}, HTTPStatus.NOT_FOUND)
        except ValueError as exc:
            self._json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        try:
            if path == "/api/statements":
                self._create_statement()
            elif path == "/api/export":
                self._export()
            elif path == "/api/lookup/refresh":
                self._json(job_lookup.refresh())
            elif path == "/api/coding/clear":
                self._clear_coding()
            else:
                self._json({"error": "Not found"}, HTTPStatus.NOT_FOUND)
        except ValueError as exc:
            self._json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)

    def do_DELETE(self) -> None:
        path = urlparse(self.path).path
        try:
            if path.startswith("/api/statements/"):
                self._delete_statement(unquote(path[len("/api/statements/"):]))
            else:
                self._json({"error": "Not found"}, HTTPStatus.NOT_FOUND)
        except ValueError as exc:
            self._json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)

    def do_PUT(self) -> None:
        path = urlparse(self.path).path
        try:
            payload = json.loads(_read_body(self).decode() or "{}")
            if path.startswith("/api/statements/"):
                self._rename_statement(unquote(path[len("/api/statements/"):]), payload)
            elif path == "/api/accounts":
                self._save_accounts(payload)
            elif path == "/api/coding":
                self._save_coding(payload)
            elif path == "/api/settings":
                self._save_settings(payload)
            elif path == "/api/workflow":
                self._save_workflow(payload)
            else:
                self._json({"error": "Not found"}, HTTPStatus.NOT_FOUND)
        except (json.JSONDecodeError, ValueError) as exc:
            self._json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)

    def _health(self) -> dict:
        records = _ready()
        count = 0
        any_csv = False
        for record in records:
            info = statements.describe(CONFIG["data_dir"], record)
            count += info["invoices"]
            any_csv = any_csv or os.path.isfile(_paths(record["id"])["csv"])
        lookup = job_lookup.snapshot() if job_lookup._cache else {"ok": False, "error": "Not loaded yet"}
        return {
            "ok": True,
            "version": VERSION,
            "invoices": count,
            "csv": any_csv,
            "statements": len(records),
            "lookup": {"enabled": job_lookup.enabled(), "ok": bool(lookup.get("ok")), "error": lookup.get("error") or ""},
        }

    def _statement_list(self) -> list[dict]:
        return [statements.describe(CONFIG["data_dir"], record) for record in _ready()]

    def _invoice_list(self) -> None:
        statement_id = _statement_from_header(self)
        record = statements.get(CONFIG["data_dir"], statement_id)
        self._json({
            "invoices": [_summary(view) for view in _views(statement_id)],
            "statement": {"id": record["id"], "name": record["name"]},
        })

    def _one_invoice(self, invoice_key: str) -> None:
        for view in _views(_statement_from_header(self)):
            if view["id"] == invoice_key:
                self._json(view)
                return
        self._json({"error": "Invoice not found"}, HTTPStatus.NOT_FOUND)

    def _create_statement(self) -> None:
        body = _read_body(self)
        filename = statements.clean_filename(self.headers.get("X-Filename") or "statement.csv")
        display_name = unquote(self.headers.get("X-Statement-Name") or "")
        lower = filename.lower()
        if lower.endswith(".xlsx"):
            raise ValueError("Upload the Lowe's .xls export, or a CSV. This is not the .xlsx file.")
        if lower.endswith(".xls") or body.startswith(b"\xd0\xcf\x11\xe0"):
            text = invoices.xls_to_csv(body)
        else:
            text = body.decode("utf-8-sig")
        record = statements.create(CONFIG["data_dir"], text, filename, display_name)
        with _lock:
            _invoice_cache.pop(record["id"], None)
        self._json({"ok": True, **statements.describe(CONFIG["data_dir"], record)})

    def _delete_statement(self, statement_id: str) -> None:
        statements.delete(CONFIG["data_dir"], statement_id)
        with _lock:
            _invoice_cache.pop(statement_id, None)
        self._json({"ok": True})

    def _rename_statement(self, statement_id: str, payload: dict) -> None:
        _ready()
        record = statements.rename(CONFIG["data_dir"], statement_id, str(payload.get("name") or ""))
        self._json(statements.describe(CONFIG["data_dir"], record))

    def _export(self) -> None:
        os.makedirs(CONFIG["out_dir"], exist_ok=True)
        raw = _read_body(self)
        payment_date = ""
        if raw.strip():
            payload = json.loads(raw.decode() or "{}")
            if not isinstance(payload, dict):
                raise ValueError("Payment date is not valid")
            payment_date = str(payload.get("payment_date") or "")
        statement_id = _statement_from_header(self)
        record = statements.get(CONFIG["data_dir"], statement_id) or {}
        name = export_vendor_invoice.output_name(label=str(record.get("name") or ""))
        dest = os.path.join(CONFIG["out_dir"], name)
        due = _workflow(statement_id).get("due") or ""
        chosen = invoices.select_due(_invoices(statement_id), due)
        if not due or not chosen:
            raise ValueError("Pick a due date that has invoices")
        result = export_vendor_invoice.export_workbook(
            chosen,
            _accounts(),
            _coding(statement_id),
            dest,
            template=CONFIG["template"],
            settings=_settings(),
            payment_date=payment_date,
        )
        if result.get("ok"):
            result["download"] = "/api/export/file/" + quote(name)
        status = HTTPStatus.OK if result.get("ok") else HTTPStatus.CONFLICT
        self._json(result, status)

    def _download(self, name: str) -> None:
        safe = os.path.basename(name)
        if safe != name or not safe.endswith(".xlsx"):
            self._json({"error": "Not found"}, HTTPStatus.NOT_FOUND)
            return
        path = os.path.join(CONFIG["out_dir"], safe)
        if not os.path.isfile(path):
            self._json({"error": "Not found"}, HTTPStatus.NOT_FOUND)
            return
        data = open(path, "rb").read()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Disposition", f'attachment; filename="{safe}"')
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _save_accounts(self, payload: dict) -> None:
        cleaned = []
        seen = set()
        for row in payload.get("accounts") or []:
            item = invoices.clean_account(row)
            if not item or item["last4"] in seen:
                continue
            seen.add(item["last4"])
            cleaned.append(item)
        if not cleaned:
            raise ValueError("No accounts to save")
        invoices.save_accounts(_accounts_path(), cleaned)
        self._json({"ok": True, "accounts": _accounts()})

    def _save_workflow(self, payload: dict) -> None:
        step = payload.get("step")
        if step not in ("code", "pay", "export"):
            raise ValueError("Unknown step")
        statement_id = _statement_from_header(self)
        current = _workflow(statement_id)
        due = str(payload.get("due") if "due" in payload else current.get("due") or "")
        chosen = invoices.select_due(_views(statement_id), due) if due else []
        if step == "pay":
            if not chosen:
                raise ValueError("Pick a due date that has invoices")
            if any(not view["ready"] for view in chosen):
                raise ValueError("Every invoice for this due date needs a project and a code first")
        paid_at = str(payload.get("paid_at") or "")
        if step == "export" and not paid_at:
            paid_at = current.get("paid_at") or ""
        if step != "export":
            paid_at = ""
        invoices._atomic_json(_paths(statement_id)["workflow"], {
            "step": step,
            "paid_at": paid_at,
            "due": due,
            "paid_accounts": statements.paid_accounts_for(current, payload),
        })
        self._json(_workflow(statement_id))

    def _apply_choice(self, current: dict, payload: dict, locked: bool) -> dict:
        if locked or payload.get("type_override") == invoices.GL_ONLY:
            current["type_override"] = invoices.GL_ONLY
            current["gl_account"] = re.sub(r"\D", "", str(payload.get("gl_account") or ""))
            current["cost_code"] = ""
            current["job"] = ""
            current["job_overridden"] = False
            return current
        current["type_override"] = ""
        current["gl_account"] = ""
        if "cost_code" in payload:
            current["cost_code"] = str(payload.get("cost_code") or "").strip()
        if payload.get("clear_job_override"):
            current["job_overridden"] = False
            current["job"] = ""
        elif payload.get("job_overridden") or payload.get("job"):
            current["job_overridden"] = True
            current["job"] = re.sub(r"\D", "", str(payload.get("job") or ""))
        return current

    def _clear_coding(self) -> None:
        statement_id = _statement_from_header(self)
        with _lock:
            current = _workflow(statement_id)
            invoices.save_coding(_paths(statement_id)["coding"], invoices.empty_coding())
            invoices._atomic_json(
                _paths(statement_id)["workflow"],
                {
                    "step": "code",
                    "paid_at": "",
                    "due": current.get("due") or "",
                    "paid_accounts": current.get("paid_accounts") or {},
                },
            )
        self._json({
            "ok": True,
            "workflow": _workflow(statement_id),
            "invoices": [_summary(view) for view in _views(statement_id)],
        })

    def _save_coding(self, payload: dict) -> None:
        statement_id = _statement_from_header(self)
        invoice_key = str(payload.get("invoice_id") or "")
        found = invoices.find_invoice(_invoices(statement_id), invoice_key)
        if found is None:
            raise ValueError("Unknown invoice")
        account = invoices.account_for(_accounts(), found["last4"])
        with _lock:
            coding = invoices.load_coding(_paths(statement_id)["coding"])
            if payload.get("scope") == "line":
                index = payload.get("line_index")
                if not isinstance(index, int):
                    raise ValueError("Unknown invoice line")
                key = invoices.coding_key(found["account"], found["number"], index)
                if payload.get("clear"):
                    coding["lines"].pop(key, None)
                else:
                    current = dict(coding["lines"].get(key) or {})
                    coding["lines"][key] = self._apply_choice(current, payload, False)
            else:
                current = dict(coding["invoices"].get(invoice_key) or {})
                coding["invoices"][invoice_key] = self._apply_choice(current, payload, bool(account.get("forced_gl")))
            invoices.save_coding(_paths(statement_id)["coding"], coding)
        view = next(item for item in _views(statement_id) if item["id"] == invoice_key)
        self._json({"ok": True, "invoice": _summary(view)})

    def _save_settings(self, payload: dict) -> None:
        current = _settings()
        for key in ("vendor", "payment_terms", "invoice_status", "company", "compensation"):
            if key in payload and str(payload[key]).strip():
                current[key] = str(payload[key]).strip()
        os.makedirs(CONFIG["data_dir"], exist_ok=True)
        with open(_settings_path(), "w", encoding="utf-8") as handle:
            json.dump(current, handle, indent=2)
            handle.write("\n")
        self._json(current)

    def _static(self, path: str) -> None:
        if path == "/":
            relative = "index.html"
        else:
            relative = path[len("/static/"):]
        relative = relative.replace("\\", "/")
        if relative.startswith("/") or ".." in relative.split("/"):
            self._json({"error": "Not found"}, HTTPStatus.NOT_FOUND)
            return
        full = os.path.join(CONFIG["static_dir"], relative)
        if not os.path.isfile(full):
            self._json({"error": "Not found"}, HTTPStatus.NOT_FOUND)
            return
        kind = "text/html; charset=utf-8"
        if full.endswith(".css"):
            kind = "text/css; charset=utf-8"
        elif full.endswith(".js"):
            kind = "text/javascript; charset=utf-8"
        data = open(full, "rb").read()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _json(self, payload: dict, status: HTTPStatus = HTTPStatus.OK) -> None:
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)


def _summary(view: dict) -> dict:
    return {
        "id": view["id"],
        "date": view["date"],
        "due": view["due"],
        "number": view["number"],
        "import_number": view["import_number"],
        "last4": view["last4"],
        "account": view["account"],
        "label": view["label"],
        "gl_only": view["gl_only"],
        "locked_gl_only": view.get("locked_gl_only", False),
        "job_number": view["job_number"],
        "job_name": view["job_name"],
        "buyer": view["buyer"],
        "po": view["po"],
        "subtotal": view["subtotal"],
        "tax": view["tax"],
        "adjustments": view["adjustments"],
        "total": view["total"],
        "outstanding": view["outstanding"],
        "code": view["code"],
        "transaction_type": view["transaction_type"],
        "ready": view["ready"],
        "reasons": view["reasons"],
        "lines": view["lines"],
    }


def _lookup_part(key: str) -> dict:
    data = job_lookup.snapshot()
    return {
        "ok": bool(data.get("ok")),
        "enabled": job_lookup.enabled(),
        "error": data.get("error") or "",
        key: data.get(key) or [],
    }


def _public_config() -> dict:
    """Values the page needs to describe the export. Nothing secret."""
    return {
        "vendor": invoices.VENDOR,
        "payment_terms": invoices.PAYMENT_TERMS,
        "cash_account": export_vendor_invoice.CASH_ACCOUNT,
        "project_cost_account": invoices.PROJECT_COST_ACCOUNT,
        "sales_tax_authority": invoices.SALES_TAX_AUTHORITY,
        "master_last4": invoices.MASTER_LAST4,
        "misc_last4": invoices.MISC_LAST4,
        "lookup_enabled": job_lookup.enabled(),
    }


def _use_https(server: ThreadingHTTPServer) -> bool:
    cert = os.environ.get("TLS_CERT", "").strip()
    key = os.environ.get("TLS_KEY", "").strip()
    if not cert or not key or not os.path.isfile(cert) or not os.path.isfile(key):
        return False
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    return True


def main() -> None:
    os.makedirs(CONFIG["data_dir"], exist_ok=True)
    os.makedirs(CONFIG["out_dir"], exist_ok=True)
    statements.ensure(CONFIG["data_dir"])
    if not os.path.isfile(_accounts_path()):
        invoices.save_accounts(_accounts_path(), invoices.default_accounts())
    server = ThreadingHTTPServer((CONFIG["host"], CONFIG["port"]), Handler)
    secure = _use_https(server)
    url = f"{'https' if secure else 'http'}://{CONFIG['host']}:{CONFIG['port']}/"
    print(f"Lowe's invoice converter {VERSION} at {url}", flush=True)
    if CONFIG["open_browser"] == "1":
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Stopped", flush=True)


if __name__ == "__main__":
    main()
