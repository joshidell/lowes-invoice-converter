"""Saved Lowe's statement files.

Each statement is a folder with its own invoice CSV, coding, and pay step.
Account links stay in the shared accounts file. The folder id does not change
when the display name does.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import threading
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

import invoices

_lock = threading.RLock()
_ID = re.compile(r"[0-9a-f]{12}")


def valid_id(value: str) -> bool:
    return bool(_ID.fullmatch(value or ""))


def index_path(data_dir: str) -> str:
    return os.path.join(data_dir, "statements.json")


def paths(data_dir: str, statement_id: str) -> dict[str, str]:
    if not valid_id(statement_id):
        raise ValueError("Unknown statement")
    folder = os.path.join(data_dir, "statements", statement_id)
    return {
        "dir": folder,
        "csv": os.path.join(folder, "invoices.csv"),
        "coding": os.path.join(folder, "coding.json"),
        "workflow": os.path.join(folder, "workflow.json"),
    }


def clean_name(value: str) -> str:
    name = re.sub(r"[\r\n\t]+", " ", str(value or ""))
    name = re.sub(r" +", " ", name).strip()[:80].strip()
    if not name:
        raise ValueError("Enter a name")
    return name


def clean_filename(value: str) -> str:
    name = os.path.basename(str(value or "").replace("\\", "/")).strip().strip('"')
    name = re.sub(r"[\r\n\x00]", "", name)
    if not name or name in (".", ".."):
        return "statement.csv"
    return name[:180]


def name_from_filename(filename: str) -> str:
    base = os.path.splitext(clean_filename(filename))[0].strip()
    try:
        return clean_name(base)
    except ValueError:
        return "Statement"


def clean_paid_accounts(raw: Any) -> dict[str, list[str]]:
    """Accounts marked paid, kept per due date."""
    if not isinstance(raw, dict):
        return {}
    cleaned: dict[str, list[str]] = {}
    for due, accounts in raw.items():
        due_text = str(due or "").strip()
        if not due_text or not isinstance(accounts, list):
            continue
        kept: list[str] = []
        for item in accounts:
            digits = re.sub(r"\D", "", str(item or ""))
            last4 = digits[-4:] if digits else ""
            if len(last4) == 4 and last4 not in kept:
                kept.append(last4)
        if kept:
            cleaned[due_text] = kept
    return cleaned


def paid_accounts_for(current: dict[str, Any], payload: dict[str, Any]) -> dict[str, list[str]]:
    if "paid_accounts" in payload:
        return clean_paid_accounts(payload.get("paid_accounts"))
    return clean_paid_accounts(current.get("paid_accounts"))


def read_workflow(path: str) -> dict[str, Any]:
    empty = {"step": "code", "paid_at": "", "due": "", "paid_accounts": {}}
    if not os.path.isfile(path):
        return empty
    with open(path, encoding="utf-8") as handle:
        stored = json.load(handle)
    if not isinstance(stored, dict):
        stored = {}
    step = stored.get("step") if stored.get("step") in ("code", "pay", "export") else "code"
    return {
        "step": step,
        "paid_at": str(stored.get("paid_at") or ""),
        "due": str(stored.get("due") or ""),
        "paid_accounts": clean_paid_accounts(stored.get("paid_accounts")),
    }


def load_index(data_dir: str) -> list[dict[str, str]]:
    path = index_path(data_dir)
    if not os.path.isfile(path):
        return []
    with open(path, encoding="utf-8") as handle:
        payload = json.load(handle)
    rows = payload.get("statements") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        return []
    kept = []
    for row in rows:
        if not isinstance(row, dict) or not valid_id(str(row.get("id") or "")):
            continue
        kept.append({
            "id": str(row["id"]),
            "name": str(row.get("name") or "Statement"),
            "filename": str(row.get("filename") or "statement.csv"),
            "uploaded_at": str(row.get("uploaded_at") or ""),
        })
    return kept


def save_index(data_dir: str, rows: list[dict[str, str]]) -> None:
    invoices._atomic_json(index_path(data_dir), {"statements": rows})


def get(data_dir: str, statement_id: str) -> dict[str, str] | None:
    if not valid_id(statement_id):
        return None
    for row in load_index(data_dir):
        if row["id"] == statement_id:
            return row
    return None


def ensure(data_dir: str) -> list[dict[str, str]]:
    """Move the old single CSV into the first statement, once."""
    with _lock:
        os.makedirs(data_dir, exist_ok=True)
        rows = load_index(data_dir)
        old_csv = os.path.join(data_dir, "invoices.csv")
        if rows or not os.path.isfile(old_csv):
            return rows
        statement_id = _new_id(rows)
        folder = paths(data_dir, statement_id)
        os.makedirs(folder["dir"], exist_ok=True)
        shutil.move(old_csv, folder["csv"])
        _move_or_default(os.path.join(data_dir, "coding.json"), folder["coding"], invoices.empty_coding())
        _move_or_default(
            os.path.join(data_dir, "workflow.json"),
            folder["workflow"],
            {"step": "code", "paid_at": "", "due": ""},
        )
        record = {
            "id": statement_id,
            "name": name_from_filename("invoices.csv"),
            "filename": "invoices.csv",
            "uploaded_at": _file_time(folder["csv"]),
        }
        save_index(data_dir, [record])
        return [record]


def create(data_dir: str, text: str, filename: str, display_name: str = "") -> dict[str, str]:
    lines = text.splitlines()
    if not lines or "Account Number" not in lines[0]:
        raise ValueError("That file does not look like a Lowe's invoice export")
    with _lock:
        os.makedirs(data_dir, exist_ok=True)
        rows = load_index(data_dir)
        statement_id = _new_id(rows)
        folder = paths(data_dir, statement_id)
        os.makedirs(folder["dir"], exist_ok=True)
        with open(folder["csv"], "w", encoding="utf-8", newline="") as handle:
            handle.write(text if text.endswith("\n") else text + "\n")
        invoices.save_coding(folder["coding"], invoices.empty_coding())
        invoices._atomic_json(folder["workflow"], {"step": "code", "paid_at": "", "due": ""})
        stored_name = clean_filename(filename)
        record = {
            "id": statement_id,
            "name": clean_name(display_name) if str(display_name or "").strip() else name_from_filename(stored_name),
            "filename": stored_name,
            "uploaded_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        }
        rows.insert(0, record)
        save_index(data_dir, rows)
        return record


def delete(data_dir: str, statement_id: str) -> None:
    if get(data_dir, statement_id) is None:
        raise ValueError("Unknown statement")
    folder = paths(data_dir, statement_id)["dir"]
    with _lock:
        save_index(data_dir, [row for row in load_index(data_dir) if row["id"] != statement_id])
        if os.path.isdir(folder):
            shutil.rmtree(folder)


def rename(data_dir: str, statement_id: str, name: str) -> dict[str, str]:
    cleaned = clean_name(name)
    with _lock:
        rows = load_index(data_dir)
        found = next((row for row in rows if row["id"] == statement_id), None)
        if found is None or not valid_id(statement_id):
            raise ValueError("Unknown statement")
        found["name"] = cleaned
        save_index(data_dir, rows)
        return dict(found)


def describe(data_dir: str, record: dict[str, str]) -> dict:
    folder = paths(data_dir, record["id"])
    parsed = invoices.load_invoices(folder["csv"]) if os.path.isfile(folder["csv"]) else []
    workflow = read_workflow(folder["workflow"])
    total = Decimal("0")
    for row in parsed:
        total += invoices.parse_money(row.get("outstanding")) or Decimal("0")
    return {
        "id": record["id"],
        "name": record["name"],
        "filename": record["filename"],
        "uploaded_at": record["uploaded_at"],
        "invoices": len(parsed),
        "due_dates": invoices.due_dates(parsed),
        "outstanding": invoices.money_text(total),
        "step": workflow["step"],
    }


def _new_id(rows: list[dict[str, str]]) -> str:
    taken = {row["id"] for row in rows}
    while True:
        statement_id = secrets.token_hex(6)
        if statement_id not in taken:
            return statement_id


def _file_time(path: str) -> str:
    stamp = datetime.fromtimestamp(os.path.getmtime(path), timezone.utc).replace(microsecond=0)
    return stamp.isoformat()


def _move_or_default(source: str, dest: str, payload: object) -> None:
    if os.path.isfile(source):
        shutil.move(source, dest)
        return
    invoices._atomic_json(dest, payload)
