# AGENTS.md: setup guide for AI assistants

This file lets an AI coding assistant (or a person) set up Lowe's Invoice Converter from scratch for someone it has never worked with. Follow the steps in order, run each **Check**, and stop to ask the user whenever a step says **Ask**. Every value below is a placeholder. Replace `<...>` with the user's own values and never invent hostnames, tokens or account numbers.

## 0. Ground rules

- **There is no login.** Anyone who can reach the port can read every uploaded statement and change all coding. Bind to `127.0.0.1`, or to a private network (LAN or VPN) the user trusts. Never port-forward it, never publish it on a public hostname, and never put it behind a public tunnel unless an authenticating proxy is in front.
- **Never print, paste or commit tokens.** Keep the lookup token in a file with mode `600` and refer to it by path.
- **Real statements contain account numbers, buyer names and amounts.** Keep `data/` and `out/` out of git (they are in `.gitignore`) and out of chat transcripts.
- **Don't change the user's accounting settings by guessing.** Ask for the vendor id, the cash account and the project-cost account (step 4).

## 1. Prerequisites

| Need | Version | Check |
| --- | --- | --- |
| git | any recent | `git --version` |
| **Either** Python | 3.10 or newer (3.12 tested) | `python3 --version` |
| **or** Docker | Engine 20.10+; Compose v2 for the NAS option | `docker --version` and `docker compose version` |
| curl | any | `curl --version` |
| Network | outbound HTTPS to PyPI (Python) or Docker Hub (Docker) at install time only | `curl -sI https://pypi.org/simple/ \| head -1` |

Python packages (installed in step 3): `openpyxl>=3.1,<4` and `xlrd>=2.0,<3`. Nothing else.

**Ask** the user:
1. Where it should run: their own computer (Python), a server or NAS with Docker, or both for testing.
2. Who should reach it: only that machine (`127.0.0.1`), the LAN or VPN, or through an existing private reverse proxy.
3. Whether they have a job/cost-code lookup endpoint (step 5). Most people don't, and the app works without one.
4. Their vendor id, cash account and project-cost account for the import (step 4).

## 2. Get the code

```bash
git clone https://github.com/joshidell/lowes-invoice-converter.git
cd lowes-invoice-converter
```

**Check:** `ls app/server.py requirements.txt .env.example` lists all three files.

## 3a. Install and run with Python (one computer)

```bash
python3 -m venv .venv
. .venv/bin/activate                 # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m unittest discover -s app/tests -t app
```

**Check:** the tests end with `Ran 26 tests ... OK`.

```bash
cp .env.example .env
# edit .env (step 4), then load it and start:
set -a; . ./.env; set +a
python app/server.py
```

**Check:** the server prints `Lowe's invoice converter 1.0.0 at http://127.0.0.1:8080/`. In a second terminal, `curl -s http://127.0.0.1:8080/api/health` returns JSON with `"ok": true`.

Notes:
- `set -a; . ./.env` is a shell `source`. Quote values that contain spaces, for example `TEMPLATE="/path/My Template.xlsx"`.
- The app does not read `.env` by itself. Variables must be in the environment.
- To keep it running, use the user's usual service manager (systemd user service, launchd, Task Scheduler). Run it as a normal user, never as root.

## 3b. Install and run with Docker (server or NAS)

Docker reads env files **literally**: no quotes and no shell expansion. Relative paths and `HOST=127.0.0.1` from `.env.example` would break inside the container, so make a separate Docker env file:

```bash
cp .env.example .env.docker
```

In `.env.docker`, set these exactly:

```
HOST=0.0.0.0
PORT=8080
DATA_DIR=/data
OUT_DIR=/out
```

Inside the container, `HOST=0.0.0.0` is correct. The **published port** decides who can reach it (below). Set any other values from step 4 without quotes.

Build and run:

```bash
docker build -t lowes-invoice-converter .
mkdir -p data out
docker run -d --name lowes-invoice-converter --restart unless-stopped \
  -p 127.0.0.1:8080:8080 \
  -v "$PWD/data:/data" -v "$PWD/out:/out" \
  --env-file .env.docker \
  lowes-invoice-converter
```

**Check:** `docker ps --filter name=lowes-invoice-converter` shows `Up`. Then `curl -s http://127.0.0.1:8080/api/health` returns `"ok": true`, and `docker logs lowes-invoice-converter` shows the start line.

### On a NAS (Docker Compose, for example a NAS "apps" or Compose manager)

Put the repo in an apps folder on the NAS, such as `<apps-dir>/lowes-invoice-converter`. Create `data/` and `out/` next to it on a dataset that is backed up, and add this `compose.yaml`:

```yaml
services:
  lowes:
    build: .
    image: lowes-invoice-converter:local
    container_name: lowes-invoice-converter
    restart: unless-stopped
    env_file: .env.docker
    environment:
      TZ: <Area/City>               # e.g. America/Chicago, for file dates
    ports:
      - "<bind-ip>:8080:8080"       # see "Binding" below
    volumes:
      - ./data:/data
      - ./out:/out
      # only if you use a token file (step 5):
      # - <secrets-dir>/job-lookup.token:/run/secrets/job-lookup.token:ro
```

```bash
docker compose up -d --build
docker compose ps
curl -s http://<bind-ip>:8080/api/health
```

**Check:** `ps` shows the service running, and the health call returns `"ok": true` from a machine that should have access.

The tested setup for this guide was a NAS running the container with a code folder, a data folder and an output folder, a private-network-only published port, and a job lookup over a private network. Data on the NAS survived restarts because `/data` and `/out` were bind-mounted.

### Binding (who can reach it)

| Choice | Python `HOST` | Docker `-p` / `ports:` | Use when |
| --- | --- | --- | --- |
| This machine only (default, safest) | `127.0.0.1` | `127.0.0.1:8080:8080` | One user on one computer, or behind a local reverse proxy |
| One private interface | the machine's LAN or VPN IP | `<private-ip>:8080:8080` | A small office LAN or a VPN such as WireGuard or Tailscale |
| All interfaces | `0.0.0.0` | `8080:8080` | Only if a host firewall already blocks everyone but trusted clients |

**Check:** from a machine that should **not** have access, `curl -m 5 http://<host>:8080/api/health` fails to connect.

### Reverse proxy and HTTPS (optional)

The app speaks plain HTTP unless you give it a certificate:

- **Built-in TLS:** set `TLS_CERT` and `TLS_KEY` to PEM files (in Docker, mount them read-only and use the in-container paths). The start line then shows `https://`. Browsers warn on a self-signed or private-CA certificate until that CA is trusted on each client.
- **Private reverse proxy (recommended for HTTPS):** keep the app on `127.0.0.1:8080` and let the existing proxy (Caddy, nginx, Traefik, a NAS proxy) terminate TLS on the private hostname. Allow upload bodies up to 20 MB, because the app rejects anything larger. If the proxy is reachable from the internet, it **must** require authentication first, for example SSO, an identity-aware access proxy or basic auth.

Minimal Caddy example (private DNS name, internal CA):

```
<private-hostname> {
    tls internal
    reverse_proxy 127.0.0.1:8080
}
```

**Check:** `curl -s https://<private-hostname>/api/health` returns `"ok": true`, adding `-k` only while testing a private CA.

## 4. Configure the import workbook

All settings are environment variables (`.env` for Python, `.env.docker` for Docker). Restart the app after any change.

| Variable | Default | Meaning | Ask the user? |
| --- | --- | --- | --- |
| `HOST` | `127.0.0.1` | Interface to listen on (step 3) | yes |
| `PORT` | `8080` | Port to listen on | if 8080 is taken |
| `DATA_DIR` | `./data` | Saved statements, account links, coding, settings | where backups live |
| `OUT_DIR` | `./out` | Finished import workbooks | no |
| `TLS_CERT`, `TLS_KEY` | empty | Optional HTTPS certificate and key (PEM) | only for built-in TLS |
| `TEMPLATE` | built automatically | The accounting system's own Vendor Invoice import template (`.xlsx`). If unset, a header-only template is built | yes. Use the real one for production |
| `VENDOR_ID` | `VENDOR01` (example) | Vendor id in the accounting system, 8 letters or digits at most | yes |
| `CASH_ACCOUNT` | `1000` (example) | Checking account the payment rows post to | yes |
| `PROJECT_COST_ACCOUNT` | `5000` (example) | Account used on project-cost lines | yes |
| `COMPANY` | `CO01` (example) | Company code | yes |
| `DIVISION` | `DIV01` (example) | Division code on every line | if they use divisions |
| `PAYMENT_TERMS` | `NET30` (example) | Payment terms code | yes |
| `SALES_TAX_AUTHORITY`, `TAXABLE` | `EXEMPT` (example), `Yes` | Tax fields. Tax is folded into the purchase amount | rarely |
| `COMPENSATION` | `None` | Vendor compensation report type | rarely |
| `MASTER_ACCOUNT_LAST4` | empty | Last 4 digits of a company master Lowe's account that must always be general ledger only | if they have one |
| `MISC_ACCOUNT_LAST4` | empty | Last 4 digits of a miscellaneous account that defaults to general ledger | if they have one |
| `JOB_LOOKUP_URL`, `JOB_LOOKUP_TOKEN`, `JOB_LOOKUP_TOKEN_FILE`, `JOB_LOOKUP_TIMEOUT` | empty, empty, empty, `30` | Optional lookup (step 5) | yes |

**Check:** `curl -s http://127.0.0.1:8080/api/config` echoes the vendor, accounts, tax authority, master and misc last-4 values and `lookup_enabled`, with no secrets. Confirm them with the user.

## 5. Optional: job and cost-code lookup

Skip this step if the user has no lookup service. With `JOB_LOOKUP_URL` empty the app makes **no network calls**, and the project, cost-code and account boxes become plain text fields (type a value and press Enter).

The endpoint must speak MCP over HTTP: JSON-RPC 2.0 by `POST`, with plain JSON responses and not SSE-only. It must offer the tools `list_jobs`, `list_cost_codes` and `list_accounts`. The README lists the response shapes. The token is sent as `Authorization: Bearer <token>`.

1. **Store the token in a file**, not in `.env`, the compose file or a command line:

   ```bash
   mkdir -p ~/.config/lowes-invoice-converter
   chmod 700 ~/.config/lowes-invoice-converter
   install -m 600 /dev/null ~/.config/lowes-invoice-converter/job-lookup.token
   cat > ~/.config/lowes-invoice-converter/job-lookup.token   # paste the token, Enter, then Ctrl-D
   ```

   **Ask** the user to paste the token themselves, or to use their password manager's CLI. Don't echo it.

   **Check:** `stat -c '%a %U' ~/.config/lowes-invoice-converter/job-lookup.token` shows `600 <user>`. `wc -c` on the file is non-zero. Don't `cat` it.

2. **Point the app at it:**
   - Python: `JOB_LOOKUP_URL=https://<lookup-host>/mcp` and `JOB_LOOKUP_TOKEN_FILE=/home/<user>/.config/lowes-invoice-converter/job-lookup.token`
   - Docker: mount the file read-only (see the commented volume in the compose file) and set `JOB_LOOKUP_TOKEN_FILE=/run/secrets/job-lookup.token`. The image runs as root by default, so a host file with mode `600` is still readable. If you add `user:` to the container, make the file owned by that UID.
   - Use `https://` for anything that leaves the machine. Plain `http://` is only acceptable on localhost or inside a VPN.

3. Restart the app.

**Check:**

```bash
curl -s http://127.0.0.1:8080/api/config | grep -o '"lookup_enabled": [a-z]*'   # true
curl -s -X POST http://127.0.0.1:8080/api/lookup/refresh | head -c 300; echo
```

The refresh returns `"ok": true` with non-empty `jobs`. In the browser, a **Refresh projects** button now appears.

## 6. End-to-end check with fake data

1. Open the app (for example `http://127.0.0.1:8080/`).
2. Upload `examples/sample-statement.csv`.
3. On **Account links**, link `...1001` to job `5001` and tick **GL only** for `...1002`.
4. On **Invoices**, give the first invoice cost code `03.10` and the second account `6000`.
5. On **Pay**, pick due date `12/15/2026`, then go to **Export** and export.

**Check:** a workbook named `Vendor Invoices sample-statement <date>.xlsx` appears in `OUT_DIR`, with invoices `500112152026` (146.48) and `100212152026` (29.53). The README shows the expected rows. Then delete the sample statement on the Files page.

Same check without a browser:

```bash
B=http://127.0.0.1:8080
ID=$(curl -s -X POST $B/api/statements -H 'X-Filename: sample-statement.csv' --data-binary @examples/sample-statement.csv | python3 -c 'import sys,json;print(json.load(sys.stdin)["id"])')
H=(-H "X-Statement: $ID" -H 'Content-Type: application/json')
curl -s -X PUT $B/api/accounts "${H[@]}" -d '{"accounts":[{"last4":"1001","label":"Example Job One","job_number":"5001"},{"last4":"1002","label":"Misc","gl_only":true}]}' >/dev/null
curl -s -X PUT $B/api/coding "${H[@]}" -d '{"scope":"invoice","invoice_id":"9700001001|100001  -AAAAAB","cost_code":"03.10"}' >/dev/null
curl -s -X PUT $B/api/coding "${H[@]}" -d '{"scope":"invoice","invoice_id":"9700001002|100002  -AAAAAC","type_override":"General Ledger Only","gl_account":"6000"}' >/dev/null
curl -s -X PUT $B/api/workflow "${H[@]}" -d '{"step":"export","due":"12/15/2026"}' >/dev/null
curl -s -X POST $B/api/export "${H[@]}" -d '{"payment_date":"2026-11-12"}'
curl -s -X DELETE $B/api/statements/$ID "${H[@]}"
```

The export call returns `"ok": true` and two `written` entries. On the user's real install, account links from this test stay on the Account links page, so remove them there if needed.

## 7. Back up and update

- **Back up** `DATA_DIR`, which holds statements, account links, coding and settings. `OUT_DIR` can be regenerated.
- **Update:** `git pull`. Then for Python, `pip install -r requirements.txt` and restart. For Docker, `docker compose up -d --build`. Run the step 6 check again.

## 8. Common failures and fixes

| Symptom | Likely cause | Fix |
| --- | --- | --- |
| `curl: (7) Failed to connect` from another machine | Bound to `127.0.0.1` (Python), or published on `127.0.0.1` (Docker) | Intended if remote access isn't wanted. Otherwise bind or publish on the private IP (step 3) |
| Docker container is up but unreachable even locally | `HOST=127.0.0.1` inside the container (an `.env` copied into Docker) | Set `HOST=0.0.0.0` in `.env.docker`, and control access with the published port |
| Data disappears after a container rebuild | `DATA_DIR=./data` (relative) in the Docker env file, or no volume | Set `DATA_DIR=/data` and `OUT_DIR=/out` and mount both volumes |
| `TEMPLATE` path not found, or a value has stray quotes | Quotes in a Docker env file are kept literally | Remove the quotes in `.env.docker`. Keep quotes only in the shell-sourced `.env` |
| `OSError: [Errno 98] Address already in use` | Port taken | Change `PORT` (Python) or the host side of `-p` (Docker) |
| Upload says `Upload the Lowe's .xls export, or a CSV` | An `.xlsx` was uploaded | Download the `.xls` or CSV invoice export from the Lowe's account instead |
| `That file does not look like a Lowe's invoice export` | Wrong report, or header row missing `Account Number` | Use the invoice export (one row per item), not a statement PDF or summary |
| Invoice stuck on "Needs coding" with a tie-out reason | Export totals don't add up, or a payment is already applied | Read the reason on the invoice. Re-export from Lowe's, or handle that invoice by hand |
| Export says `Template is missing ...` | `TEMPLATE` points at a different workbook layout | Use the accounting system's Vendor Invoice import template, or unset `TEMPLATE` to use the built-in header-only one |
| `Vendor must be at most 8 letters or digits` | `VENDOR_ID` too long or has symbols | Use the exact vendor id from the accounting system |
| Lookup: `Lookup service answered 401` or `403` | Wrong token, wrong file, or an access proxy in front | Check `JOB_LOOKUP_TOKEN_FILE` points at the right file and the token is current. If an access proxy is in front of the lookup service, the app can only send a Bearer token, so give it a path the proxy allows for that token |
| Lookup: `could not be reached` or `did not answer in time` | DNS, VPN down, firewall, or a plain-HTTP or HTTPS mismatch | From the same host or container, run `curl -sS -X POST -H 'Content-Type: application/json' -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}' <JOB_LOOKUP_URL>` without the token. Any HTTP status means the network path works |
| Lookup: `CERTIFICATE_VERIFY_FAILED` | Lookup service uses a private CA | Add that CA to the system or container trust store (`SSL_CERT_FILE=<ca.pem>` also works for Python), or use a publicly trusted certificate. Don't disable verification |
| Token file "not found" in Docker | File not mounted, or wrong in-container path | Mount it read-only and set `JOB_LOOKUP_TOKEN_FILE` to the **container** path |
| Page loads old JS or CSS after an update | Browser or PWA cache | Use **Clear site cache** in the header, or hard-reload |

## 9. Do not expose publicly

- No public port-forward, no public DNS record and no public tunnel to this app. It has **no login**.
- Don't publish `8080:8080` on an internet-facing host without a firewall.
- Never commit `.env`, `.env.docker`, token files, `data/` or `out/`, and never paste their contents into chats or issues.
- Keep the lookup token's file at mode `600` and its directory at `700`. Rotate the token by overwriting the file and restarting.
