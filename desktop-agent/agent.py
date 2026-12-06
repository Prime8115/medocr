"""MediScan Desktop Agent (Windows companion app).

Bridges the cloud backend to legacy pharmacy software that has no API: it polls
for approved documents queued for this shop and writes CSV/JSON files into a
folder the local software imports (or that staff open manually).

First run:  python agent.py --pair CODE
Then:       python agent.py         (polls forever)
Update:     python agent.py --update  (when the console says one is out)

Package for shop PCs with:  pyinstaller --onefile agent.py
"""
import argparse
import csv
import hashlib
import io
import json
import os
import re
import sys
import time

import requests

CONFIG_PATH = os.environ.get("MEDISCAN_AGENT_CONFIG", "agent_config.json")
AGENT_VERSION = "1.1.0"
VERSION_HEADER = "X-MediScan-Agent-Version"
# How often a running agent asks whether a newer release is out.
UPDATE_CHECK_SECONDS = 6 * 3600


def load_config() -> dict:
    if not os.path.exists(CONFIG_PATH):
        return {}
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def save_config(cfg: dict) -> None:
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)


def pair(base_url: str, code: str) -> None:
    resp = requests.post(f"{base_url}/v1/agent/pair", json={"code": code}, timeout=30)
    resp.raise_for_status()
    data = resp.json()
    cfg = load_config()
    cfg.update(
        {
            "base_url": base_url,
            "agent_token": data["agent_token"],
            "connector_id": data["connector_id"],
            "output_dir": cfg.get("output_dir", "./mediscan_out"),
            "poll_seconds": cfg.get("poll_seconds", 15),
        }
    )
    save_config(cfg)
    print(f"Paired successfully. Config written to {CONFIG_PATH}")


def _flatten(field) -> str:
    if isinstance(field, dict):
        return "" if field.get("value") is None else str(field.get("value"))
    return "" if field is None else str(field)


def _rows(payload: dict):
    data = payload.get("data", {}) or {}
    doc_type = payload.get("doc_type")
    doc_id = payload.get("document_id", "")
    if doc_type == "invoice":
        supplier = _flatten((data.get("supplier") or {}).get("name"))
        for item in data.get("line_items", []) or []:
            yield {
                "document_id": doc_id, "supplier": supplier,
                "description": _flatten(item.get("description")),
                "batch_no": _flatten(item.get("batch_no")),
                "expiry": _flatten(item.get("expiry")),
                "quantity": _flatten(item.get("quantity")),
                "mrp": _flatten(item.get("mrp")), "rate": _flatten(item.get("rate")),
                "amount": _flatten(item.get("amount")), "hsn": _flatten(item.get("hsn")),
                "gst_percent": _flatten(item.get("gst_percent")),
            }
    else:
        patient = _flatten((data.get("patient") or {}).get("name"))
        for med in data.get("medications", []) or []:
            yield {
                "document_id": doc_id, "patient": patient,
                "medication": _flatten(med.get("name")),
                "strength": _flatten(med.get("strength")),
                "frequency": _flatten(med.get("frequency")),
                "duration": _flatten(med.get("duration")),
            }


def write_files(output_dir: str, delivery: dict) -> None:
    os.makedirs(output_dir, exist_ok=True)
    payload = delivery["payload"]
    stem = delivery["document_id"]

    with open(os.path.join(output_dir, f"{stem}.json"), "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)

    # The connection's own columns (its profile or column list, set in the
    # console) when it has them; this agent's standard columns otherwise.
    if payload.get("rows") and payload.get("row_columns"):
        rows, fieldnames = payload["rows"], list(payload["row_columns"])
    else:
        rows = list(_rows(payload))
        fieldnames = list(rows[0].keys()) if rows else []
    if rows:
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
        with open(os.path.join(output_dir, f"{stem}.csv"), "w", encoding="utf-8", newline="") as f:
            f.write(buf.getvalue())


def poll_once(cfg: dict) -> int:
    base_url = cfg["base_url"]
    headers = _headers(cfg)
    resp = requests.get(f"{base_url}/v1/agent/deliveries", headers=headers, timeout=30)
    resp.raise_for_status()
    deliveries = resp.json()

    handled = 0
    for delivery in deliveries:
        try:
            write_files(cfg["output_dir"], delivery)
            ack = requests.post(
                f"{base_url}/v1/agent/deliveries/{delivery['id']}/ack", headers=headers, timeout=30
            )
            ack.raise_for_status()
            handled += 1
            print(f"Delivered {delivery['document_id']} -> {cfg['output_dir']}")
        except (requests.RequestException, OSError) as exc:
            print(f"Failed to process {delivery.get('id')}: {exc}", file=sys.stderr)
    return handled


def _headers(cfg: dict) -> dict:
    return {"Authorization": f"Bearer {cfg['agent_token']}", VERSION_HEADER: AGENT_VERSION}


def _version(text) -> tuple:
    parts = re.findall(r"\d+", str(text or ""))[:3]
    return tuple(int(p) for p in parts) if parts else ()


def check_update(cfg: dict) -> dict:
    """What the server says about releases: {"latest", "update_available",
    "download_url", "sha256"}. Prints a notice when one is out."""
    resp = requests.get(f"{cfg['base_url']}/v1/agent/version", headers=_headers(cfg), timeout=30)
    resp.raise_for_status()
    info = resp.json()
    if _version(info.get("latest")) > _version(AGENT_VERSION):
        print(f"MediScan Agent {info['latest']} is available (this is {AGENT_VERSION}). "
              "Run: agent --update", file=sys.stderr)
    return info


def install_update(cfg: dict, target: str = None) -> str:
    """Download the latest release, check its SHA-256, and put it in place.

    Run as agent.py, the script is replaced. Run as agent.exe (it cannot
    overwrite itself while running), the new release is saved beside it as
    agent-<version>.exe for the Scheduled Task to point at. Returns the path
    written; raises RuntimeError and writes nothing when the download does not
    match the published checksum."""
    info = check_update(cfg)
    latest = info.get("latest")
    if not (_version(latest) > _version(AGENT_VERSION)):
        raise RuntimeError(f"Already up to date ({AGENT_VERSION}).")
    url, digest = info.get("download_url"), (info.get("sha256") or "").lower()
    if not url or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise RuntimeError("No download is published for this release yet; ask MediScan support.")
    data = requests.get(url, timeout=120).content
    if hashlib.sha256(data).hexdigest() != digest:
        raise RuntimeError("The download did not match its published checksum; nothing was changed.")
    frozen = getattr(sys, "frozen", False)
    here = os.path.abspath(sys.executable if frozen else __file__)
    if target is None:
        target = os.path.join(os.path.dirname(here), f"agent-{latest}.exe") if frozen else here
    temp = target + ".download"
    with open(temp, "wb") as f:
        f.write(data)
    os.replace(temp, target)
    print(f"Installed MediScan Agent {latest} at {target}. Restart the agent to use it.")
    return target


def run_loop(cfg: dict) -> None:
    interval = cfg.get("poll_seconds", 15)
    print(f"MediScan Agent {AGENT_VERSION}. Polling every {interval}s. Output: {cfg['output_dir']}. Ctrl+C to stop.")
    next_check = 0.0
    while True:
        try:
            if time.time() >= next_check:
                next_check = time.time() + UPDATE_CHECK_SECONDS
                check_update(cfg)
            poll_once(cfg)
        except requests.RequestException as exc:
            print(f"Poll error (will retry): {exc}", file=sys.stderr)
        time.sleep(interval)


def main():
    parser = argparse.ArgumentParser(description="MediScan Desktop Agent")
    parser.add_argument("--pair", metavar="CODE", help="Pair using a one-time code")
    parser.add_argument("--base-url", default=os.environ.get("MEDISCAN_BASE_URL", "http://localhost:8080"))
    parser.add_argument("--once", action="store_true", help="Poll a single time and exit")
    parser.add_argument("--update", action="store_true", help="Download and install the latest release")
    parser.add_argument("--version", action="version", version=f"MediScan Agent {AGENT_VERSION}")
    args = parser.parse_args()

    if args.pair:
        pair(args.base_url, args.pair)
        return

    cfg = load_config()
    if not cfg.get("agent_token"):
        print("Not paired. Run: python agent.py --pair CODE", file=sys.stderr)
        sys.exit(1)

    if args.update:
        try:
            install_update(cfg)
        except (RuntimeError, requests.RequestException, OSError) as exc:
            print(f"Update not installed: {exc}", file=sys.stderr)
            sys.exit(1)
        return
    if args.once:
        poll_once(cfg)
    else:
        run_loop(cfg)


if __name__ == "__main__":
    main()
