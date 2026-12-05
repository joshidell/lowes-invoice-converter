"""Optional job, cost-code, and chart-of-accounts lookup.

If JOB_LOOKUP_URL is set, the app asks that endpoint for the list of jobs, cost
codes, and general-ledger accounts. The endpoint must speak MCP over plain
HTTP (JSON-RPC 2.0 POST) and offer three tools: list_jobs, list_cost_codes, and
list_accounts. See the README for the response shapes.

If JOB_LOOKUP_URL is not set, nothing is contacted. The app then lets you type
the job number, cost code, and account yourself.

The token is read from JOB_LOOKUP_TOKEN, or from the file named by
JOB_LOOKUP_TOKEN_FILE. Responses are kept in memory and are not written to disk.
"""

from __future__ import annotations

import json
import os
import socket
import threading
import urllib.error
import urllib.request
from typing import Any

URL = os.environ.get("JOB_LOOKUP_URL", "").strip()
TOKEN_FILE = os.environ.get("JOB_LOOKUP_TOKEN_FILE", "").strip()
TIMEOUT = int(os.environ.get("JOB_LOOKUP_TIMEOUT", "30") or "30")

_lock = threading.Lock()
_cache: dict[str, Any] = {}
_rpc_id = 0


def enabled() -> bool:
    return bool(URL)


def load_token() -> str:
    """Return the bearer token, or an empty string if none is configured."""
    if os.environ.get("JOB_LOOKUP_TOKEN"):
        return os.environ["JOB_LOOKUP_TOKEN"].strip()
    if TOKEN_FILE and os.path.isfile(TOKEN_FILE):
        with open(TOKEN_FILE, encoding="utf-8") as handle:
            return handle.read().strip()
    return ""


def _post(body: dict[str, Any], token: str) -> dict[str, Any]:
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "lowes-invoice-converter/1",
    }
    if token:
        headers["Authorization"] = "Bearer " + token
    request = urllib.request.Request(URL, data=json.dumps(body).encode(), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            return json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Lookup service answered {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Lookup service could not be reached: {exc.reason}") from exc
    except (TimeoutError, socket.timeout) as exc:
        raise RuntimeError("Lookup service did not answer in time") from exc


def _rpc(method: str, params: dict[str, Any] | None, token: str) -> dict[str, Any]:
    global _rpc_id
    _rpc_id += 1
    message = _post({"jsonrpc": "2.0", "id": _rpc_id, "method": method, "params": params or {}}, token)
    if "error" in message:
        raise RuntimeError(str(message["error"]))
    return message.get("result") or {}


def _tool(name: str, token: str, **arguments: Any) -> Any:
    result = _rpc("tools/call", {"name": name, "arguments": arguments}, token)
    if result.get("isError"):
        text = ((result.get("content") or [{}])[0]).get("text") or "Lookup tool failed"
        raise RuntimeError(text)
    text = ((result.get("content") or [{}])[0]).get("text") or "{}"
    return json.loads(text)


def refresh() -> dict[str, Any]:
    if not enabled():
        payload = {"ok": False, "enabled": False, "error": "", "jobs": [], "cost_codes": [], "gl_accounts": []}
        with _lock:
            _cache.clear()
            _cache.update(payload)
        return payload
    key = load_token()
    try:
        _rpc("initialize", {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "lowes-invoice-converter", "version": "1"},
        }, key)
        jobs_payload = _tool("list_jobs", key)
        codes_payload = _tool("list_cost_codes", key)
        accounts_payload = _tool("list_accounts", key)
    except (RuntimeError, OSError, json.JSONDecodeError) as exc:
        payload = {"ok": False, "error": str(exc)}
        with _lock:
            _cache.clear()
            _cache.update(payload)
        return payload
    jobs = []
    for job in jobs_payload.get("jobs") or []:
        number = str(job.get("job_number") or "").strip()
        if not number:
            continue
        jobs.append({"job_number": number, "name": str(job.get("name") or "").strip()})
    codes = []
    for code in codes_payload.get("codes") or []:
        codes.append({
            "code": str(code.get("code") or "").strip(),
            "description": str(code.get("description") or "").strip(),
            "division": str(code.get("division") or "").strip(),
            "division_title": str(code.get("division_title") or "").strip(),
        })
    accounts = []
    for account in accounts_payload.get("accounts") or []:
        accounts.append({
            "number": str(account.get("number") or "").strip(),
            "name": str(account.get("name") or "").strip(),
            "type": str(account.get("type") or "").strip(),
            "class": str(account.get("class") or "").strip(),
            "transaction_type": str(account.get("transaction_type") or "").strip(),
        })
    payload = {
        "ok": True,
        "enabled": True,
        "error": "",
        "jobs": jobs,
        "cost_codes": [code for code in codes if code["code"]],
        "gl_accounts": [account for account in accounts if account["number"]],
    }
    with _lock:
        _cache.clear()
        _cache.update(payload)
    return payload


def snapshot() -> dict[str, Any]:
    with _lock:
        if _cache:
            return dict(_cache)
    return refresh()


def job_names() -> dict[str, str]:
    data = snapshot()
    if not data.get("ok"):
        return {}
    return {job["job_number"]: job["name"] for job in data.get("jobs") or []}
