# MediScan Desktop Agent (Windows)

A tiny companion app for pharmacy PCs. It receives approved documents from the
MediScan cloud and drops **CSV + JSON** files into a folder your billing/inventory
software can import — no API needed on the software's side. The agent reports
that a file was written; it cannot confirm that the software imported it.

## How it works

```
Cloud backend  ──(agent polls, authenticated)──►  Desktop Agent  ──writes files──►  C:\PharmacySoftware\import
```

The owner creates a **Desktop Agent** connector in MediScan Settings and gets a
one-time **pairing code**. You pair the agent once; it then polls for new
documents and writes files until stopped.

## Install

1. Install Python 3.10+ (or use the packaged `agent.exe`).
2. `pip install -r requirements.txt`
3. Copy `agent_config.example.json` to `agent_config.json` and set `output_dir`
   to your software's import folder.

## Pair (one time)

```powershell
python agent.py --pair ABCD1234 --base-url https://api.mediscan.example.com
```

This stores a long-lived agent token in `agent_config.json`. **Keep this file
private** — it authorizes this PC to receive your shop's data.

## Run

```powershell
python agent.py            # polls forever
python agent.py --once     # single poll (useful for testing)
```

## Run automatically at startup (recommended)

Register a Windows Scheduled Task that runs `python agent.py` (or `agent.exe`)
"At log on" with "Restart on failure". Point "Start in" at this folder.

## Package as a single .exe

```powershell
pip install pyinstaller
pyinstaller --onefile agent.py
# dist\agent.exe is self-contained
```

## Output

For each approved document the agent writes:
- `<document_id>.json` — the full structured payload
- `<document_id>.csv` — one row per invoice line. When the connection has a
  profile or its own column list (Integrations → the connection → **Columns**),
  the CSV has exactly those columns and headings; otherwise the agent's
  standard columns.

## Updates

The agent reports its version (`agent --version`) each time it polls; the
console shows it beside the connection, with when it last polled, and says when
a newer release is out. A running agent also checks every 6 hours and prints a
notice.

```powershell
python agent.py --update     # or: agent.exe --update
```

downloads the release, checks it against its published SHA-256 (nothing is
changed if it does not match), and installs it: `agent.py` is replaced in place;
`agent.exe` cannot replace itself while running, so the new release is saved
beside it as `agent-<version>.exe` - point the Scheduled Task at it and restart.

### Publishing a release

1. Bump `AGENT_VERSION` in `agent.py` (a published release is never replaced).
2. Run the **Desktop agent release** workflow (Actions tab). It builds
   `mediscan-agent-<version>.exe` on Windows, checks it starts, and publishes it
   as the GitHub Release `agent-v<version>` with its `.sha256`.
3. Pin that checksum in `backend/app/services/agent_release.py` (`PUBLISHED`)
   and set `AGENT_LATEST_VERSION`; once deployed, agents are offered it.

An install hosting its own build sets `AGENT_DOWNLOAD_URL` and `AGENT_SHA256`
instead.

## Security notes

- The agent token is scoped to a single connector/shop and can be revoked by
  deleting/disabling the connector in MediScan.
- The agent only makes **outbound** HTTPS calls; no inbound ports are opened.
