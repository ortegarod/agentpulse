#!/usr/bin/env python3
"""
agentpulse-node — watches ~/.openclaw/agents/ for new usage events
and ships them to the agentpulse server.
"""

import json
import os
import time
import socket
import glob
import sqlite3
import requests
import psutil
from pathlib import Path
from datetime import datetime

# ── config ──────────────────────────────────────────────────────────────────
CONFIG = {
    "agent_name": os.environ.get("AGENTPULSE_AGENT_NAME", socket.gethostname()),
    "server_url": os.environ.get("AGENTPULSE_SERVER_URL", "http://localhost:8731"),
    "openclaw_agents_dir": os.path.expanduser("~/.openclaw/agents"),
    "gateway_port": int(os.environ.get("AGENTPULSE_GATEWAY_PORT", 18789)),
    "ship_interval": float(os.environ.get("AGENTPULSE_SHIP_INTERVAL", 5)),  # seconds
}

# ── state: track byte offset per file so we only read new lines ──────────────
file_offsets: dict[str, int] = {}


def get_session_files() -> list[str]:
    pattern = os.path.join(CONFIG["openclaw_agents_dir"], "*/sessions/*.jsonl")
    return glob.glob(pattern)


def tail_new_lines(filepath: str) -> list[str]:
    """Return only lines added since last check."""
    offset = file_offsets.get(filepath, 0)
    try:
        with open(filepath, "rb") as f:
            f.seek(offset)
            new_data = f.read()
            file_offsets[filepath] = offset + len(new_data)
        return [line for line in new_data.decode("utf-8", errors="replace").splitlines() if line.strip()]
    except (OSError, IOError):
        return []


def parse_usage_line(raw: str, filepath: str) -> dict | None:
    """Extract a usage event from an assistant message line."""
    try:
        obj = json.loads(raw)
    except json.JSONDecodeError:
        return None

    if obj.get("type") != "message":
        return None
    msg = obj.get("message", {})
    if msg.get("role") != "assistant":
        return None
    # usage is inside message{}, not at top level
    usage = msg.get("usage")
    if not usage:
        return None

    cost = usage.get("cost", {})
    session_id = Path(filepath).stem  # filename without .jsonl

    # extract agent dir name (e.g. "main", "research-openai")
    parts = Path(filepath).parts
    try:
        agents_idx = parts.index("agents")
        agent_dir = parts[agents_idx + 1]
    except (ValueError, IndexError):
        agent_dir = "unknown"

    return {
        "agent_name": CONFIG["agent_name"],
        "agent_dir": agent_dir,
        "model": msg.get("model", obj.get("model", "unknown")),
        "session_id": session_id,
        "input_tokens": usage.get("input", 0),
        "output_tokens": usage.get("output", 0),
        "cache_read_tokens": usage.get("cacheRead", 0),
        "cache_write_tokens": usage.get("cacheWrite", 0),
        "total_tokens": usage.get("totalTokens", 0),
        "cost_input": cost.get("input", 0),
        "cost_output": cost.get("output", 0),
        "cost_cache_read": cost.get("cacheRead", 0),
        "cost_cache_write": cost.get("cacheWrite", 0),
        "cost_total": cost.get("total", 0),
        "ts": msg.get("timestamp", obj.get("timestamp", int(time.time() * 1000))),
    }


def gateway_status() -> str:
    """Check if OpenClaw gateway is up."""
    try:
        s = socket.create_connection(("127.0.0.1", CONFIG["gateway_port"]), timeout=1)
        s.close()
        return "up"
    except OSError:
        return "down"


def system_stats() -> dict:
    return {
        "cpu_pct": psutil.cpu_percent(interval=None),
        "ram_pct": psutil.virtual_memory().percent,
        "ram_used_mb": psutil.virtual_memory().used // (1024 * 1024),
    }


def ship(events: list[dict]) -> bool:
    """POST events to agentpulse server."""
    if not events:
        return True
    try:
        r = requests.post(
            f"{CONFIG['server_url']}/ingest",
            json=events,
            timeout=5,
        )
        return r.status_code == 200
    except requests.RequestException as e:
        print(f"[node] ship error: {e}")
        return False


def heartbeat() -> bool:
    """POST a heartbeat (gateway + system stats) to server."""
    payload = {
        "agent_name": CONFIG["agent_name"],
        "gateway": gateway_status(),
        **system_stats(),
        "ts": int(time.time() * 1000),
    }
    try:
        r = requests.post(
            f"{CONFIG['server_url']}/heartbeat",
            json=payload,
            timeout=5,
        )
        return r.status_code == 200
    except requests.RequestException:
        return False


def scan_all_history():
    """On first run, scan all existing session files from the beginning."""
    print("[node] scanning existing sessions...")
    batch = []
    for filepath in get_session_files():
        # read entire file
        try:
            with open(filepath, "r", errors="replace") as f:
                lines = f.readlines()
            # record offset so future tails start from end
            with open(filepath, "rb") as f:
                f.seek(0, 2)
                file_offsets[filepath] = f.tell()
        except OSError:
            continue

        for line in lines:
            event = parse_usage_line(line.strip(), filepath)
            if event:
                batch.append(event)

    if batch:
        ship(batch)
        print(f"[node] backfilled {len(batch)} historical events")


def run():
    print(f"[node] starting — agent={CONFIG['agent_name']} server={CONFIG['server_url']}")
    scan_all_history()

    last_heartbeat = 0
    heartbeat_interval = 30  # seconds

    while True:
        # collect new usage events
        batch = []
        for filepath in get_session_files():
            for line in tail_new_lines(filepath):
                event = parse_usage_line(line, filepath)
                if event:
                    batch.append(event)

        if batch:
            ok = ship(batch)
            print(f"[node] shipped {len(batch)} events {'✓' if ok else '✗'}")

        # heartbeat every 30s
        now = time.time()
        if now - last_heartbeat >= heartbeat_interval:
            heartbeat()
            last_heartbeat = now

        time.sleep(CONFIG["ship_interval"])


if __name__ == "__main__":
    run()
