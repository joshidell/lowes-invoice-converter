"""The filled workbook follows the Vendor Invoice import chapter."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from datetime import date

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)

import export_vendor_invoice as export  # noqa: E402
import invoices  # noqa: E402
from tests import seeded_accounts  # noqa: E402
import openpyxl  # noqa: E402

HEADER = (
    "Account Number,Invoice Date,Invoice Due Date,Invoice#,PO#,Store,Buyer Name,Status,"
    "SKU,SkuDesc,Quantity,Unit,Price,Ex Price,Sub,Tax,Total Invoice,Adjustments,"
    "Payments Applied,Total Amount Outstanding\n"
)

FILE = HEADER + (
    "9700001001,10/06/2026,12/15/2026,100001  -AAAAAB,00,0001,DOE JANE,OP,"
    "000000000076972,2-in x 8-in board,10,PC,$13.69,$136.90,,,,,,\n"
    "9700001001,10/06/2026,12/15/2026,100001  -AAAAAB,00,0001,DOE JANE,OP,"
    ",SALES TAX,1,EA,$13.35,$13.35,,,,,,\n"
    "9700001001,10/06/2026,12/15/2026,100001  -AAAAAB,00,0001,DOE JANE,OP,"
    "000000000155670,PROMOTIONAL DISCOUNT APPL,1,EA,$0.00,$0.00,,,,,,\n"
    "9700001001,10/06/2026,12/15/2026,100001  -AAAAAB,00,0001,DOE JANE,,,,,,"
    ",,$ 136.90,$ 13.35,$ 150.25,$ -2.74,$ 0.00,$ 147.51,\n"
    "9700001002,11/02/2026,12/15/2026,100002  -AAAAAC,,0001,ROE RICHARD,OP,"
    "000000000060,White 5-in light,1,EA,$27.60,$27.60,,,,,,\n"
    "9700001002,11/02/2026,12/15/2026,100002  -AAAAAC,,0001,ROE RICHARD,OP,"
    ",SALES TAX,1,EA,$2.69,$2.69,,,,,,\n"
    "9700001002,11/02/2026,12/15/2026,100002  -AAAAAC,,0001,ROE RICHARD,,,,,,"
    ",,$ 27.60,$ 2.69,$ 30.29,$ -0.54,$ 0.00,$ 29.75,\n"
)


def column_map(sheet) -> dict[str, int]:
    return {str(cell.value).strip(): cell.column for cell in sheet[1] if cell.value}


class ExportTests(unittest.TestCase):
    def test_project_and_general_ledger_lines(self):
        handle = tempfile.NamedTemporaryFile("w", delete=False, suffix=".csv", encoding="utf-8", newline="")
        handle.write(FILE)
        handle.close()
        dest = tempfile.NamedTemporaryFile(delete=False, suffix=".xlsx").name
        try:
            loaded = invoices.load_invoices(handle.name)
            accounts = invoices.merge_accounts(seeded_accounts(), loaded)
            for row in accounts:
                if row["last4"] == "1001":
                    row["job_number"] = "5001"
                    row["label"] = "5001 SAMPLE ONE"
            coding = {
                "9700001001|100001  -AAAAAB|0": {"cost_code": "03.10"},
                "9700001002|100002  -AAAAAC|0": {"gl_account": "6000"},
            }
            result = export.export_workbook(loaded, accounts, coding, dest, payment_date="2026-11-12")
            self.assertTrue(result["ok"], result)
            self.assertEqual(len(result["written"]), 2)
            book = openpyxl.load_workbook(dest)
            header = book["Vendor Invoice"]
            lines = book["Distribution Line"]
            h = column_map(header)
            d = column_map(lines)
            def row_with(sheet, columns, field, value):
                for row in range(2, sheet.max_row + 1):
                    if sheet.cell(row, columns[field]).value == value:
                        return row
                self.fail(f"{value} not on {sheet.title}")

            project = row_with(header, h, "Invoice Number", "500112152026")
            self.assertEqual(header.cell(project, h["Vendor"]).value, "VENDOR01")
            self.assertEqual(header.cell(project, h["Payment Terms"]).value, "NET30")
            self.assertEqual(header.cell(project, h["Control Company"]).value, "CO01")
            self.assertEqual(header.cell(project, h["Invoice Status"]).value, "Manual Payment")
            self.assertEqual(header.cell(project, h["Vendor Compensation Report Type"]).value, "None")
            self.assertEqual(header.cell(project, h["Purchase Amount"]).value, "147.51")
            self.assertEqual(header.cell(project, h["Tax Amount"]).value, "0.00")
            self.assertEqual(header.cell(project, h["Discount Amount"]).value, "0.00")
            self.assertEqual(header.cell(project, h["Invoice Date"]).value, "11/12/2026")
            self.assertEqual(header.cell(project, h["Posting Date"]).value, "11/12/2026")
            self.assertEqual(header.cell(project, h["Net Due Date"]).value, "12/15/2026")
            self.assertEqual(header.cell(project, h["Memo"]).value, "5001 SAMPLE ONE due 12/15/2026")
            self.assertEqual(header.cell(project, h["Discount Due Date"]).value, "12/15/2026")
            self.assertEqual(header.cell(project, h["Vendor"]).number_format, "@")
            self.assertIsInstance(header.cell(project, h["Control Company"]).value, str)

            project_line = row_with(lines, d, "Invoice Number", "500112152026")
            self.assertEqual(lines.cell(project_line, d["Transaction Type"]).value, "Project Cost")
            self.assertEqual(lines.cell(project_line, d["Profit Center"]).value, "5001")
            self.assertEqual(lines.cell(project_line, d["Cost Code"]).value, "03.10")
            self.assertEqual(lines.cell(project_line, d["Cost Type"]).value, "Material")
            self.assertEqual(lines.cell(project_line, d["Cost Account"]).value, "5000")
            self.assertEqual(lines.cell(project_line, d["Division"]).value, "DIV01")
            self.assertEqual(lines.cell(project_line, d["Sales Tax Authority"]).value, "EXEMPT")
            self.assertEqual(lines.cell(project_line, d["Taxable"]).value, "Yes")
            self.assertEqual(lines.cell(project_line, d["Purchase Amount"]).value, "147.51")
            self.assertEqual(lines.cell(project_line, d["Tax Amount"]).value, "0.00")
            self.assertIn(lines.cell(project_line, d["Unit of Measure"]).value, (None, ""))
            self.assertEqual(lines.cell(project_line, d["Quantity"]).value, "10")
            self.assertEqual(lines.cell(project_line, d["Description"]).value, "76972 2-in x 8-in board")
            self.assertEqual(lines.cell(project_line, d["Vendor"]).value, "VENDOR01")

            ledger = row_with(lines, d, "Invoice Number", "100212152026")
            self.assertEqual(lines.cell(ledger, d["Transaction Type"]).value, "General Ledger Only")
            self.assertIn(lines.cell(ledger, d["Profit Center"]).value, (None, ""))
            self.assertIn(lines.cell(ledger, d["Cost Code"]).value, (None, ""))
            self.assertIn(lines.cell(ledger, d["Cost Type"]).value, (None, ""))
            self.assertEqual(lines.cell(ledger, d["Cost Account"]).value, "6000")

            pay = book["Payment"]
            pcols = column_map(pay)
            paid = row_with(pay, pcols, "Invoice Number", "500112152026")
            self.assertEqual(pay.cell(paid, pcols["Vendor"]).value, "VENDOR01")
            self.assertEqual(pay.cell(paid, pcols["Payment Company"]).value, "CO01")
            self.assertEqual(pay.cell(paid, pcols["Cash Account"]).value, "1000")
            self.assertEqual(pay.cell(paid, pcols["Payment Type"]).value, "Electronic Funds Transfer")
            self.assertEqual(pay.cell(paid, pcols["Payment Posting Date"]).value, "11/12/2026")
            self.assertEqual(pay.cell(paid, pcols["Transaction Number"]).value, "Lowes 5001 1001")
            self.assertEqual(pay.cell(paid, pcols["Transaction Date"]).value, "11/12/2026")
            self.assertEqual(pay.cell(paid, pcols["Transaction Type"]).value, "Checking")
            self.assertIsNone(lines.freeze_panes)
            misc = row_with(pay, pcols, "Invoice Number", "100212152026")
            self.assertEqual(pay.cell(misc, pcols["Transaction Number"]).value, "Lowes 1002")
            self.assertEqual(book["Distribution Line Tax Detail"].cell(2, 1).value, None)
            self.assertEqual(book["Purchase Order Line Item"].cell(2, 1).value, None)
            book.close()
        finally:
            os.remove(handle.name)
            if os.path.exists(dest):
                os.remove(dest)

    def test_whole_invoice_coding_fills_every_line(self):
        handle = tempfile.NamedTemporaryFile("w", delete=False, suffix=".csv", encoding="utf-8", newline="")
        handle.write(FILE)
        handle.close()
        dest = tempfile.NamedTemporaryFile(delete=False, suffix=".xlsx").name
        try:
            loaded = invoices.load_invoices(handle.name)
            accounts = invoices.merge_accounts(seeded_accounts(), loaded)
            coding = {"invoices": {
                "9700001001|100001  -AAAAAB": {"cost_code": "03.20", "job": "5001", "job_overridden": True},
                "9700001002|100002  -AAAAAC": {"type_override": "General Ledger Only", "gl_account": "6000"},
            }}
            result = export.export_workbook(loaded, accounts, coding, dest)
            self.assertTrue(result["ok"], result)
            book = openpyxl.load_workbook(dest)
            lines = book["Distribution Line"]
            columns = column_map(lines)
            found = {}
            for row in range(2, lines.max_row + 1):
                found[lines.cell(row, columns["Invoice Number"]).value] = row
            project = found["500112152026"]
            self.assertEqual(lines.cell(project, columns["Cost Code"]).value, "03.20")
            self.assertEqual(lines.cell(project, columns["Profit Center"]).value, "5001")
            ledger = found["100212152026"]
            self.assertEqual(lines.cell(ledger, columns["Cost Account"]).value, "6000")
            self.assertEqual(lines.cell(ledger, columns["Transaction Type"]).value, "General Ledger Only")
            book.close()
        finally:
            os.remove(handle.name)
            if os.path.exists(dest):
                os.remove(dest)

    def test_one_file_has_one_invoice_per_project_and_many_lines(self):
        extra = (
            "9700001001,10/20/2026,12/15/2026,100200  -AAAAAA,00,0001,DOE JANE,OP,"
            "000000000000111,nails,2,EA,$5.00,$10.00,,,,,,\n"
            "9700001001,10/20/2026,12/15/2026,100200  -AAAAAA,00,0001,DOE JANE,OP,"
            ",SALES TAX,1,EA,$0.97,$0.97,,,,,,\n"
            "9700001001,10/20/2026,12/15/2026,100200  -AAAAAA,00,0001,DOE JANE,,,,,,"
            ",,$ 10.00,$ 0.97,$ 10.97,$ 0.00,$ 0.00,$ 10.97,\n"
        )
        handle = tempfile.NamedTemporaryFile("w", delete=False, suffix=".csv", encoding="utf-8", newline="")
        handle.write(FILE + extra)
        handle.close()
        dest = tempfile.NamedTemporaryFile(delete=False, suffix=".xlsx").name
        try:
            loaded = invoices.load_invoices(handle.name)
            accounts = invoices.merge_accounts(seeded_accounts(), loaded)
            for row in accounts:
                if row["last4"] == "1001":
                    row["job_number"] = "5001"
            coding = {"invoices": {
                "9700001001|100001  -AAAAAB": {"cost_code": "03.10", "job": "5001", "job_overridden": True},
                "9700001001|100200  -AAAAAA": {"cost_code": "03.20", "job": "5001", "job_overridden": True},
                "9700001002|100002  -AAAAAC": {"type_override": "General Ledger Only", "gl_account": "6000"},
            }}
            result = export.export_workbook(loaded, accounts, coding, dest)
            self.assertTrue(result["ok"], result)
            self.assertEqual([item["import_number"] for item in result["written"]], ["500112152026", "100212152026"])
            self.assertEqual(result["written"][0]["lines"], 2)
            book = openpyxl.load_workbook(dest)
            header = book["Vendor Invoice"]
            lines = book["Distribution Line"]
            h = column_map(header)
            d = column_map(lines)
            numbers = [header.cell(row, h["Invoice Number"]).value for row in range(2, 4)]
            self.assertEqual(numbers, ["500112152026", "100212152026"])
            self.assertEqual(header.cell(2, h["Purchase Amount"]).value, "158.48")
            self.assertEqual(header.cell(2, h["Tax Amount"]).value, "0.00")
            project_rows = [
                row for row in range(2, lines.max_row + 1)
                if lines.cell(row, d["Invoice Number"]).value == "500112152026"
            ]
            self.assertEqual(
                [lines.cell(row, d["Description"]).value for row in project_rows],
                ["111 nails", "76972 2-in x 8-in board"],
            )
            self.assertEqual([lines.cell(row, d["Line Number"]).value for row in project_rows], ["1", "2"])
            nail = project_rows[0]
            self.assertEqual(lines.cell(nail, d["Cost Code"]).value, "03.20")
            self.assertEqual(lines.cell(nail, d["Profit Center"]).value, "5001")
            book.close()
        finally:
            os.remove(handle.name)
            if os.path.exists(dest):
                os.remove(dest)

    def test_payment_date_is_the_thursday_before_the_fifteenth(self):
        self.assertEqual(export.thursday_before_the_fifteenth(date(2026, 11, 12)), date(2026, 11, 12))
        self.assertEqual(export.thursday_before_the_fifteenth(date(2026, 10, 1)), date(2026, 10, 8))
        self.assertEqual(export.payment_posting_date(None, date(2026, 12, 20)), "12/10/2026")
        self.assertEqual(export.payment_posting_date("2026-11-05", date(2026, 11, 12)), "11/5/2026")

    def test_a_payment_stops_the_file(self):
        text = HEADER + (
            "9700001001,10/06/2026,12/15/2026,100,00,0001,DOE JANE,OP,"
            "1,board,1,EA,$10.00,$10.00,,,,,,\n"
            "9700001001,10/06/2026,12/15/2026,100,00,0001,DOE JANE,,,,,,"
            ",,$ 10.00,$ 0.00,$ 10.00,$ 0.00,$ 10.00,$ 0.00,\n"
        )
        handle = tempfile.NamedTemporaryFile("w", delete=False, suffix=".csv", encoding="utf-8", newline="")
        handle.write(text)
        handle.close()
        dest = tempfile.NamedTemporaryFile(delete=False, suffix=".xlsx").name
        os.remove(dest)
        try:
            loaded = invoices.load_invoices(handle.name)
            accounts = [{"last4": "1001", "label": "", "job_number": "5001", "gl_only": False, "account_numbers": []}]
            coding = {"9700001001|100|0": {"cost_code": "03.10"}}
            result = export.export_workbook(loaded, accounts, coding, dest)
            self.assertFalse(result["ok"])
            self.assertIn("payment", result["error"])
            self.assertFalse(os.path.exists(dest))
        finally:
            os.remove(handle.name)


if __name__ == "__main__":
    unittest.main()
