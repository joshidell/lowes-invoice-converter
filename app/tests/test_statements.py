"""Saved statement files: migrate, upload, and rename."""

from __future__ import annotations

import http.client
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)

import export_vendor_invoice  # noqa: E402
import job_lookup  # noqa: E402
import invoices  # noqa: E402
import server  # noqa: E402
import statements  # noqa: E402

HEADER = (
    "Account Number,Invoice Date,Invoice Due Date,Invoice#,PO#,Store,Buyer Name,Status,"
    "SKU,SkuDesc,Quantity,Unit,Price,Ex Price,Sub,Tax,Total Invoice,Adjustments,"
    "Payments Applied,Total Amount Outstanding\n"
)
SAMPLE = HEADER + (
    "9700001003,10/27/2026,12/15/2026,100003  -AAAAAD,00,0001,DOE JANE,OP,"
    "000000000089,elbow,1,EA,$42.73,$42.73,,,,,,\n"
    "9700001003,10/27/2026,12/15/2026,100003  -AAAAAD,00,0001,DOE JANE,,,,,,"
    ",,$ 46.73,$ 4.56,$ 51.29,$ -0.93,$ 0.00,$ 50.36,\n"
)


class StatementStorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_migrate_keeps_coding_and_leaves_accounts(self):
        with open(os.path.join(self.data, "invoices.csv"), "w", encoding="utf-8", newline="") as handle:
            handle.write(SAMPLE)
        invoices._atomic_json(os.path.join(self.data, "coding.json"), {"lines": {"kept": {"cost_code": "01.02"}}, "invoices": {}})
        invoices._atomic_json(os.path.join(self.data, "workflow.json"), {"step": "pay", "paid_at": "", "due": "12/15/2026"})
        invoices._atomic_json(os.path.join(self.data, "accounts.json"), {"accounts": []})

        rows = statements.ensure(self.data)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["name"], "invoices")
        self.assertEqual(rows[0]["filename"], "invoices.csv")
        self.assertFalse(os.path.isfile(os.path.join(self.data, "invoices.csv")))
        self.assertTrue(os.path.isfile(os.path.join(self.data, "accounts.json")))
        folder = statements.paths(self.data, rows[0]["id"])
        coding = invoices.load_coding(folder["coding"])
        self.assertEqual(coding["lines"]["kept"]["cost_code"], "01.02")
        workflow = statements.read_workflow(folder["workflow"])
        self.assertEqual(workflow["due"], "12/15/2026")
        self.assertEqual(workflow["step"], "pay")
        self.assertEqual(workflow["paid_accounts"], {})
        self.assertEqual(statements.ensure(self.data), rows)

        with open(os.path.join(self.data, "invoices.csv"), "w", encoding="utf-8", newline="") as handle:
            handle.write(SAMPLE)
        self.assertEqual(len(statements.ensure(self.data)), 1)
        self.assertTrue(os.path.isfile(os.path.join(self.data, "invoices.csv")))

    def test_paid_accounts_stay_with_the_due_date(self):
        saved = statements.clean_paid_accounts({
            "12/15/2026": ["1001", "1001", "not-a-number", "1002"],
            "": ["1234"],
            "01/15/2027": "1002",
        })
        self.assertEqual(saved, {"12/15/2026": ["1001", "1002"]})
        current = {"paid_accounts": saved}
        self.assertEqual(statements.paid_accounts_for(current, {"step": "export"}), saved)
        self.assertEqual(
            statements.paid_accounts_for(current, {"paid_accounts": {"12/15/2026": ["1006"]}}),
            {"12/15/2026": ["1006"]},
        )

    def test_create_rename_and_list(self):
        with self.assertRaises(ValueError):
            statements.create(self.data, "not a lowes file\n", "notes.csv")
        record = statements.create(self.data, SAMPLE, r"C:\bills\November 2026.csv")
        self.assertEqual(record["name"], "November 2026")
        self.assertEqual(record["filename"], "November 2026.csv")
        info = statements.describe(self.data, record)
        self.assertEqual(info["invoices"], 1)
        self.assertEqual(info["due_dates"], ["12/15/2026"])
        self.assertEqual(info["outstanding"], "50.36")
        self.assertEqual(info["step"], "code")
        folder = statements.paths(self.data, record["id"])["dir"]

        with self.assertRaises(ValueError):
            statements.rename(self.data, record["id"], "   ")
        renamed = statements.rename(self.data, record["id"], " December statement ")
        self.assertEqual(renamed["id"], record["id"])
        self.assertEqual(renamed["name"], "December statement")
        self.assertEqual(statements.paths(self.data, record["id"])["dir"], folder)
        self.assertTrue(os.path.isfile(os.path.join(folder, "invoices.csv")))
        named = statements.create(self.data, SAMPLE, "invoices.xls", "December bills")
        self.assertEqual(named["name"], "December bills")
        self.assertEqual(named["filename"], "invoices.xls")
        statements.delete(self.data, named["id"])
        self.assertIsNone(statements.get(self.data, named["id"]))
        self.assertFalse(os.path.isdir(statements.paths(self.data, named["id"])["dir"]))

    def test_export_name_keeps_the_statement_name(self):
        name = export_vendor_invoice.output_name(label="11-17-26", suffix="b13f2b8ba0c3")
        self.assertTrue(name.startswith("Vendor Invoices 11-17-26 "))
        self.assertTrue(name.endswith(".xlsx"))
        self.assertNotIn("b13f2b8ba0c3", name)
        self.assertNotIn("11 17 26", name)


class StatementApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = dict(server.CONFIG)
        server.CONFIG["data_dir"] = self.tmp.name
        server.CONFIG["out_dir"] = os.path.join(self.tmp.name, "out")
        os.makedirs(server.CONFIG["out_dir"], exist_ok=True)
        server._invoice_cache.clear()
        self.old_cache = dict(job_lookup._cache)
        job_lookup._cache.clear()
        job_lookup._cache.update({"ok": True, "error": "", "jobs": [], "cost_codes": [], "gl_accounts": []})
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.httpd.server_address[1]

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        server.CONFIG.clear()
        server.CONFIG.update(self.old)
        server._invoice_cache.clear()
        job_lookup._cache.clear()
        job_lookup._cache.update(self.old_cache)
        self.tmp.cleanup()

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        conn.request(method, path, body=body, headers=headers or {})
        response = conn.getresponse()
        payload = json.loads(response.read().decode() or "{}")
        status = response.status
        conn.close()
        return status, payload

    def test_upload_open_and_rename(self):
        status, missing = self.request("GET", "/api/invoices")
        self.assertEqual(status, 400)
        self.assertIn("Open a statement", missing["error"])

        status, created = self.request(
            "POST",
            "/api/statements",
            body=SAMPLE.encode(),
            headers={"Content-Type": "text/csv", "X-Filename": "November.csv"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(created["name"], "November")
        self.assertEqual(created["invoices"], 1)
        statement_id = created["id"]

        status, listed = self.request("GET", "/api/statements")
        self.assertEqual(status, 200)
        self.assertEqual(listed["statements"][0]["id"], statement_id)

        status, opened = self.request("GET", "/api/invoices", headers={"X-Statement": statement_id})
        self.assertEqual(status, 200)
        self.assertEqual(opened["statement"]["name"], "November")
        self.assertEqual(len(opened["invoices"]), 1)

        status, renamed = self.request(
            "PUT",
            "/api/statements/" + statement_id,
            body=json.dumps({"name": "December bills"}).encode(),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(renamed["name"], "December bills")
        self.assertEqual(renamed["id"], statement_id)

        status, blank = self.request(
            "PUT",
            "/api/statements/" + statement_id,
            body=json.dumps({"name": " "}).encode(),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(status, 400)

        health_status, health = self.request("GET", "/api/health")
        self.assertEqual(health_status, 200)
        self.assertTrue(health["csv"])
        self.assertEqual(health["invoices"], 1)
        self.assertEqual(health["statements"], 1)
        self.assertFalse(os.path.isfile(os.path.join(self.tmp.name, "coding.json")))


if __name__ == "__main__":
    unittest.main()
