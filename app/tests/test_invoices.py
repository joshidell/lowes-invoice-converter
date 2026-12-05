"""Parser, account links, and line coding."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from decimal import Decimal

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)

import invoices  # noqa: E402
from tests import seeded_accounts  # noqa: E402

HEADER = (
    "Account Number,Invoice Date,Invoice Due Date,Invoice#,PO#,Store,Buyer Name,Status,"
    "SKU,SkuDesc,Quantity,Unit,Price,Ex Price,Sub,Tax,Total Invoice,Adjustments,"
    "Payments Applied,Total Amount Outstanding\n"
)

# The second item also has a dollar amount in Sub. That row is still an item.
QUIRK = HEADER + (
    "9700001003,10/27/2026,12/15/2026,100003  -AAAAAD,00,0001,DOE JANE,OP,"
    "000000000089,elbow,1,EA,$42.73,$42.73,,,,,,\n"
    "9700001003,10/27/2026,12/15/2026,100003  -AAAAAD,00,0001,DOE JANE,OP,"
    "000000000073,3-in Schedule 40,1,EA,$4.00,$4.00,$4.00,,,,,\n"
    "9700001003,10/27/2026,12/15/2026,100003  -AAAAAD,00,0001,DOE JANE,OP,"
    ",SALES TAX,1,EA,$4.56,$4.56,,,,,,\n"
    "9700001003,10/27/2026,12/15/2026,100003  -AAAAAD,00,0001,DOE JANE,,,,,,"
    ",,$ 46.73,$ 4.56,$ 51.29,$ -0.93,$ 0.00,$ 50.36,\n"
)

CREDIT = HEADER + (
    "9700001004,10/06/2026,12/15/2026,100004  -AAAAAE,00,0001,DOE JANE,OP,"
    "000000000001,returned board,1,EA,$-264.29,$-264.29,,,,,,\n"
    "9700001004,10/06/2026,12/15/2026,100004  -AAAAAE,00,0001,DOE JANE,OP,"
    ",SALES TAX,1,EA,$-25.77,$-25.77,,,,,,\n"
    "9700001004,10/06/2026,12/15/2026,100004  -AAAAAE,00,0001,DOE JANE,,,,,,"
    ",,$ -264.29,$ -25.77,$ -290.06,$ 5.29,$ 0.00,$ -284.77,\n"
)


def write_csv(text: str) -> str:
    handle = tempfile.NamedTemporaryFile("w", delete=False, suffix=".csv", encoding="utf-8", newline="")
    handle.write(text)
    handle.close()
    return handle.name


class ParseTests(unittest.TestCase):
    def test_money_signs_and_spaces(self):
        self.assertEqual(invoices.parse_money("$ -264.29"), Decimal("-264.29"))
        self.assertEqual(invoices.parse_money("$-2.74"), Decimal("-2.74"))
        self.assertEqual(invoices.parse_money("$ 5.29"), Decimal("5.29"))
        self.assertEqual(invoices.parse_money("$ 136.90 "), Decimal("136.90"))

    def test_sub_on_an_item_row_is_not_the_invoice_total(self):
        path = write_csv(QUIRK)
        try:
            found = invoices.load_invoices(path)
        finally:
            os.remove(path)
        self.assertEqual(len(found), 1)
        invoice = found[0]
        self.assertEqual(invoice["subtotal"], "46.73")
        merchandise = invoices.merchandise_lines(invoice)
        self.assertEqual(len(merchandise), 2)
        self.assertEqual(merchandise[1]["description"], "3-in Schedule 40")
        self.assertEqual(merchandise[1]["extended"], "4.00")
        self.assertEqual(invoice["tax"], "4.56")
        self.assertEqual(merchandise[0]["with_tax"], "46.90")
        self.assertEqual(merchandise[1]["with_tax"], "4.39")
        self.assertFalse(any(line["kind"] == "tax" and line.get("index") is not None for line in invoice["lines"]))

    def test_credit_discount_flips_the_adjustment(self):
        path = write_csv(CREDIT)
        try:
            invoice = invoices.load_invoices(path)[0]
        finally:
            os.remove(path)
        self.assertEqual(invoice["adjustments"], "5.29")
        self.assertEqual(invoice["discount"], "-5.29")
        self.assertEqual(invoice["outstanding"], "-284.77")
        self.assertEqual(invoices.merchandise_lines(invoice)[0]["with_tax"], "-290.06")
        self.assertEqual(invoices.tie_out_reasons(invoice), [])

    def test_invoice_number_is_alphanumeric_and_at_most_20(self):
        self.assertEqual(invoices.import_invoice_number("100001  -AAAAAB"), "100001AAAAAB")
        self.assertEqual(len(invoices.import_invoice_number("A" * 30)), 20)

    def test_a_comma_inside_the_description_stays_in_the_description(self):
        text = HEADER + (
            "9700001003,10/27/2026,01/15/2027,100003  -AAAAAD,00,0001,ROE RICHARD,OP,"
            "000000000073018,3-in Schedule 40, Schedul,1,EA,$4.00,$4.00 , ,\n"
            "9700001003,10/27/2026,01/15/2027,100003  -AAAAAD,00,0001,ROE RICHARD , , , , , , , ,"
            "$ 4.00,$ 0.00,$ 4.00,$ 0.00,$ 0.00,$ 4.00,\n"
        )
        path = write_csv(text)
        try:
            invoice = invoices.load_invoices(path)[0]
        finally:
            os.remove(path)
        line = invoices.merchandise_lines(invoice)[0]
        self.assertEqual(line["description"], "3-in Schedule 40, Schedul")
        self.assertEqual(line["quantity"], "1")
        self.assertEqual(line["unit"], "EA")
        self.assertEqual(line["extended"], "4.00")
        self.assertEqual(invoice["subtotal"], "4.00")

    def test_quoted_csv_keeps_commas_and_ties_out(self):
        # An .xls export is converted to quoted CSV text, so commas stay inside the description.
        text = HEADER + (
            '9700001003,10/27/2026,12/15/2026,100003  -AAAAAD,00,0001,DOE JANE,OP,'
            '000000000089,"elbow, 2-in",1,EA,$4.00,$4.00,,,,,,\n'
            '9700001003,10/27/2026,12/15/2026,100003  -AAAAAD,00,0001,DOE JANE,,,,,,'
            ',,$ 4.00,$ 0.00,$ 4.00,$ 0.00,$ 0.00,$ 4.00,\n'
        )
        saved = write_csv(text)
        try:
            loaded = invoices.load_invoices(saved)
        finally:
            os.remove(saved)
        self.assertEqual(len(loaded), 1)
        self.assertEqual(invoices.tie_out_reasons(loaded[0]), [])
        descriptions = [line["description"] for invoice in loaded for line in invoice["lines"]]
        self.assertEqual(descriptions, ["elbow, 2-in"])

    def test_last_four(self):
        self.assertEqual(invoices.last4("9700001003"), "1003")
        self.assertEqual(invoices.last4("5"), "0005")


class CodingTests(unittest.TestCase):
    def test_misc_account_is_always_general_ledger_only(self):
        invoice = {
            "account": "97001002",
            "last4": "1002",
            "number": "1",
            "import_number": "1",
        }
        line = {"index": 0}
        account = invoices.account_for(seeded_accounts(), "1002")
        coded = invoices.effective_line(invoice, line, account, {})
        self.assertTrue(account["gl_only"])
        self.assertFalse(account["forced_gl"])
        self.assertEqual(coded["transaction_type"], "General Ledger Only")
        self.assertFalse(coded["locked_gl_only"])
        self.assertEqual(coded["job"], "")
        switched = invoices.effective_line(invoice, line, account, {"97001002|1|0": {"job_overridden": True, "job": "5001", "cost_code": "03.30"}})
        self.assertEqual(switched["transaction_type"], "Project Cost")
        self.assertEqual(switched["job"], "5001")
        self.assertEqual(switched["cost_code"], "03.30")
        self.assertEqual(coded["cost_code"], "")
        self.assertEqual(coded["cost_type"], "")
        self.assertFalse(coded["ready"])
        coded = invoices.effective_line(invoice, line, account, {"97001002|1|0": {"gl_account": "6000"}})
        self.assertTrue(coded["ready"])
        self.assertEqual(coded["gl_account"], "6000")

    def test_project_defaults_from_the_account_and_a_line_can_override_it(self):
        invoice = {"account": "1", "number": "9"}
        line = {"index": 0}
        account = {"last4": "1001", "job_number": "5001", "gl_only": False}
        coded = invoices.effective_line(invoice, line, account, {})
        self.assertEqual(coded["transaction_type"], "Project Cost")
        self.assertEqual(coded["job"], "5001")
        self.assertEqual(coded["gl_account"], "5000")
        self.assertEqual(coded["cost_type"], "Material")
        self.assertFalse(coded["ready"])
        stored = {"1|9|0": {"job_overridden": True, "job": "5002", "cost_code": "03.10"}}
        coded = invoices.effective_line(invoice, line, account, stored)
        self.assertEqual(coded["job"], "5002")
        self.assertTrue(coded["ready"])

    def test_a_project_line_can_switch_to_general_ledger(self):
        invoice = {"account": "1", "number": "9"}
        line = {"index": 0}
        account = {"last4": "1001", "job_number": "5001", "gl_only": False}
        stored = {"1|9|0": {"type_override": "General Ledger Only", "gl_account": "6000"}}
        coded = invoices.effective_line(invoice, line, account, stored)
        self.assertEqual(coded["transaction_type"], "General Ledger Only")
        self.assertFalse(coded["locked_gl_only"])
        self.assertEqual(coded["job"], "")
        self.assertEqual(coded["gl_account"], "6000")

    def test_invoice_code_applies_until_a_line_is_changed(self):
        invoice = {"account": "1", "number": "9"}
        account = {"last4": "1001", "job_number": "5001", "gl_only": False}
        coding = {"invoices": {"1|9": {"cost_code": "03.20", "job": "5001", "job_overridden": True}}}
        first = invoices.effective_line(invoice, {"index": 0}, account, coding)
        second = invoices.effective_line(invoice, {"index": 1}, account, coding)
        self.assertEqual(first["cost_code"], "03.20")
        self.assertEqual(second["job"], "5001")
        self.assertTrue(first["follows_invoice"])
        coding["lines"] = {"1|9|1": {"cost_code": "03.30", "job_overridden": True, "job": "5002"}}
        changed = invoices.effective_line(invoice, {"index": 1}, account, coding)
        self.assertEqual(changed["job"], "5002")
        self.assertEqual(changed["cost_code"], "03.30")
        self.assertFalse(changed["follows_invoice"])
        self.assertEqual(invoices.effective_line(invoice, {"index": 0}, account, coding)["cost_code"], "03.20")

    def test_a_general_ledger_code_switches_the_invoice(self):
        invoice = {"account": "1", "number": "9"}
        account = {"last4": "1001", "job_number": "5001", "gl_only": False}
        coding = {"invoices": {"1|9": {"type_override": "General Ledger Only", "gl_account": "6000"}}}
        coded = invoices.effective_line(invoice, {"index": 0}, account, coding)
        self.assertEqual(coded["transaction_type"], "General Ledger Only")
        self.assertEqual(coded["gl_account"], "6000")
        self.assertEqual(coded["cost_code"], "")
        self.assertTrue(coded["ready"])

    def test_pay_summary_adds_outstanding_by_account(self):
        views = [
            {"last4": "1003", "account": "9700001003", "label": "", "job_number": "5001", "job_name": "Sample One",
             "gl_only": False, "number": "B", "date": "10/02/2026", "subtotal": "-4.00", "tax": "-0.40",
             "adjustments": "0.08", "outstanding": "-4.32", "lines": [{"job": "5002"}]},
            {"last4": "1003", "account": "9700001003", "label": "", "job_number": "5001", "job_name": "Sample One",
             "gl_only": False, "number": "A", "date": "10/01/2026", "subtotal": "10.00", "tax": "1.00",
             "adjustments": "-0.20", "outstanding": "10.80", "lines": [{"job": "5001"}]},
        ]
        summary = invoices.pay_summary(views)
        self.assertEqual(summary["outstanding"], "6.48")
        self.assertEqual(summary["groups"][0]["count"], 2)
        self.assertEqual([item["number"] for item in summary["groups"][0]["invoices"]], ["A", "B"])
        self.assertTrue(summary["groups"][0]["split"])
        later = dict(views[0], last4="9999", job_number="5003", job_name="Sample Three")
        ordered = invoices.pay_summary(views + [later])
        self.assertEqual([group["job_number"] for group in ordered["groups"]], ["5001", "5003"])

    def test_master_account_is_always_general_ledger_only(self):
        account = invoices.account_for(seeded_accounts(), "1099")
        self.assertTrue(account["gl_only"])
        self.assertTrue(account["forced_gl"])
        self.assertEqual(account["job_number"], "")
        cleaned = invoices.clean_account({
            "last4": "1099",
            "label": "EXAMPLE MASTER ACCOUNT",
            "job_number": "5001",
            "gl_only": False,
        })
        self.assertTrue(cleaned["gl_only"])
        self.assertEqual(cleaned["job_number"], "")
        statement = invoices.clean_account({"last4": "1002", "label": "MISCELLANEOUS", "gl_only": False, "job_number": "5001"})
        self.assertFalse(statement["forced_gl"])
        self.assertFalse(statement["gl_only"])
        self.assertEqual(statement["job_number"], "5001")
        default_misc = invoices.clean_account({"last4": "1002", "label": "MISCELLANEOUS", "gl_only": True})
        self.assertTrue(default_misc["gl_only"])
        self.assertFalse(default_misc["forced_gl"])
        invoice = {"account": "97001099", "last4": "1099", "number": "1", "import_number": "1"}
        coded = invoices.effective_line(invoice, {"index": 0}, account, {})
        self.assertEqual(coded["transaction_type"], "General Ledger Only")
        self.assertTrue(coded["locked_gl_only"])

    def test_due_dates_select_one_payment(self):
        rows = [
            {"due": "01/15/2027", "number": "later"},
            {"due": "12/15/2026", "number": "sooner"},
            {"due": "12/15/2026", "number": "also"},
        ]
        self.assertEqual(invoices.due_dates(rows), ["12/15/2026", "01/15/2027"])
        chosen = invoices.select_due(rows, "12/15/2026")
        self.assertEqual([row["number"] for row in chosen], ["sooner", "also"])

    def test_new_account_numbers_surface_as_unlinked(self):
        saved = seeded_accounts()
        invoices_in = [{"last4": "1003", "account": "9700001003"}]
        merged = invoices.merge_accounts(saved, invoices_in)
        self.assertEqual(merged[0]["last4"], "1003")
        self.assertEqual(merged[0]["account_numbers"], ["9700001003"])
        self.assertFalse(merged[0]["gl_only"])
        self.assertEqual(merged[0]["job_number"], "")


if __name__ == "__main__":
    unittest.main()
