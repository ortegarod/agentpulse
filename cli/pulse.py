#!/usr/bin/env python3
"""
pulse — agentpulse CLI viewer
Streams live token usage across all agents from the agentpulse server.

Usage:
  python3 pulse.py [--server http://HOST:8731] [--interval 3]
"""

import argparse
import os
import time
import sys
from datetime import datetime, timezone

import requests
from rich.console import Console
from rich.table import Table
from rich.live import Live
from rich.panel import Panel
from rich.columns import Columns
from rich.text import Text
from rich import box

DEFAULT_SERVER = os.environ.get("AGENTPULSE_SERVER_URL", "http://localhost:8731")
DEFAULT_INTERVAL = 3  # seconds between refresh

console = Console()


def fmt_cost(v: float) -> str:
    if v >= 1:
        return f"[bold yellow]${v:.3f}[/]"
    return f"[green]${v:.4f}[/]"


def fmt_tokens(n: int) -> str:
    if n >= 1_000_000:
        return f"{n/1_000_000:.1f}M"
    if n >= 1_000:
        return f"{n/1_000:.1f}K"
    return str(n)


def fmt_ts(ms: int) -> str:
    try:
        dt = datetime.fromtimestamp(ms / 1000, tz=timezone.utc).astimezone()
        return dt.strftime("%H:%M:%S")
    except Exception:
        return "—"


def age_seconds(ms: int) -> float:
    return (time.time() * 1000 - ms) / 1000


def gateway_badge(status: str, age_s: float) -> str:
    if age_s > 120:
        return "[dim]◌ stale[/]"
    if status == "up":
        return "[bold green]● up[/]"
    return "[bold red]● down[/]"


def build_display(data: dict) -> list:
    now_ms = data.get("server_ts", int(time.time() * 1000))
    heartbeats = {h["agent_name"]: h for h in data.get("heartbeats", [])}

    panels = []

    # ── today summary ─────────────────────────────────────────────────────────
    today = data.get("today", [])
    # aggregate by agent (may have multiple model rows)
    agent_today: dict[str, dict] = {}
    for row in today:
        a = row["agent_name"]
        if a not in agent_today:
            agent_today[a] = {"total_tokens": 0, "cost_total": 0.0, "turns": 0, "models": set()}
        agent_today[a]["total_tokens"] += row["total_tokens"]
        agent_today[a]["cost_total"]   += row["cost_total"]
        agent_today[a]["turns"]        += row["turns"]
        agent_today[a]["models"].add(row["model"])

    tbl = Table(
        title="[bold]Fleet — Today[/]",
        box=box.ROUNDED,
        show_footer=True,
        expand=True,
    )
    tbl.add_column("Agent",   style="bold cyan",   footer="TOTAL")
    tbl.add_column("Gateway", justify="center")
    tbl.add_column("Model(s)", style="dim")
    tbl.add_column("Tokens",  justify="right")
    tbl.add_column("Turns",   justify="right")
    tbl.add_column("Cost",    justify="right",
                   footer=fmt_cost(sum(v["cost_total"] for v in agent_today.values())))

    # include agents seen in heartbeats even if no usage today
    all_agents = set(agent_today.keys()) | set(heartbeats.keys())

    for agent in sorted(all_agents):
        hb = heartbeats.get(agent, {})
        gw_age = age_seconds(hb.get("ts", 0)) if hb else 9999
        gw = gateway_badge(hb.get("gateway", "?"), gw_age)
        usage = agent_today.get(agent)
        if usage:
            models = ", ".join(sorted(m.split("/")[-1] for m in usage["models"]))
            tbl.add_row(
                agent,
                gw,
                models,
                fmt_tokens(usage["total_tokens"]),
                str(usage["turns"]),
                fmt_cost(usage["cost_total"]),
            )
        else:
            tbl.add_row(agent, gw, "—", "—", "—", "[dim]$0[/]")

    panels.append(tbl)

    # ── model breakdown (today) ───────────────────────────────────────────────
    model_agg: dict[str, dict] = {}
    for row in today:
        m = row["model"].split("/")[-1]  # strip provider prefix
        if m not in model_agg:
            model_agg[m] = {"total_tokens": 0, "cost_total": 0.0, "turns": 0}
        model_agg[m]["total_tokens"] += row["total_tokens"]
        model_agg[m]["cost_total"]   += row["cost_total"]
        model_agg[m]["turns"]        += row["turns"]

    mtbl = Table(title="[bold]Models — Today[/]", box=box.ROUNDED, expand=True)
    mtbl.add_column("Model",  style="bold magenta")
    mtbl.add_column("Tokens", justify="right")
    mtbl.add_column("Turns",  justify="right")
    mtbl.add_column("Cost",   justify="right")
    for m, v in sorted(model_agg.items(), key=lambda x: -x[1]["cost_total"]):
        mtbl.add_row(m, fmt_tokens(v["total_tokens"]), str(v["turns"]), fmt_cost(v["cost_total"]))

    panels.append(mtbl)

    # ── system stats ──────────────────────────────────────────────────────────
    if heartbeats:
        stbl = Table(title="[bold]System[/]", box=box.ROUNDED, expand=True)
        stbl.add_column("Agent",    style="bold cyan")
        stbl.add_column("CPU %",    justify="right")
        stbl.add_column("RAM %",    justify="right")
        stbl.add_column("RAM used", justify="right")
        stbl.add_column("Last seen", justify="right")
        for agent, hb in sorted(heartbeats.items()):
            age_s = age_seconds(hb.get("ts", 0))
            stbl.add_row(
                agent,
                f"{hb.get('cpu_pct', 0):.0f}%",
                f"{hb.get('ram_pct', 0):.0f}%",
                f"{hb.get('ram_used_mb', 0):,} MB",
                f"{int(age_s)}s ago" if age_s < 3600 else "[dim]long ago[/]",
            )
        panels.append(stbl)

    # ── recent events ─────────────────────────────────────────────────────────
    recent = data.get("recent", [])
    rtbl = Table(title="[bold]Recent Events[/]", box=box.ROUNDED, expand=True)
    rtbl.add_column("Time",    style="dim",         width=10)
    rtbl.add_column("Agent",   style="bold cyan")
    rtbl.add_column("Model",   style="magenta")
    rtbl.add_column("Tokens",  justify="right")
    rtbl.add_column("Cost",    justify="right")
    for ev in recent:
        rtbl.add_row(
            fmt_ts(ev["ts"]),
            ev["agent_name"],
            ev["model"].split("/")[-1],
            fmt_tokens(ev["total_tokens"]),
            fmt_cost(ev["cost_total"]),
        )
    panels.append(rtbl)

    # ── all-time ─────────────────────────────────────────────────────────────
    atbl = Table(title="[bold]All-Time[/]", box=box.ROUNDED, expand=True)
    atbl.add_column("Agent",  style="bold cyan")
    atbl.add_column("Tokens", justify="right")
    atbl.add_column("Turns",  justify="right")
    atbl.add_column("Cost",   justify="right")
    for row in data.get("all_time", []):
        atbl.add_row(
            row["agent_name"],
            fmt_tokens(row["total_tokens"]),
            str(row["turns"]),
            fmt_cost(row["cost_total"]),
        )
    panels.append(atbl)

    return panels


def fetch(server: str) -> dict | None:
    try:
        r = requests.get(f"{server}/summary", timeout=5)
        r.raise_for_status()
        return r.json()
    except Exception as e:
        return None


def run(server: str, interval: int):
    with Live(console=console, refresh_per_second=1, screen=True) as live:
        while True:
            data = fetch(server)
            if data is None:
                live.update(Panel(
                    f"[red]Cannot reach server at {server}[/]\nRetrying...",
                    title="agentpulse"
                ))
            else:
                from rich.console import Group
                tables = build_display(data)
                ts = datetime.now().strftime("%H:%M:%S")
                header = Text(f" agentpulse  ·  {ts}  ·  refreshing every {interval}s",
                              style="bold white on dark_blue")
                live.update(Group(header, *tables))
            time.sleep(interval)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="agentpulse — live fleet token monitor")
    parser.add_argument("--server",   default=DEFAULT_SERVER, help="agentpulse server URL")
    parser.add_argument("--interval", default=DEFAULT_INTERVAL, type=int, help="refresh interval (seconds)")
    args = parser.parse_args()
    console.print(f"[bold]agentpulse[/] connecting to [cyan]{args.server}[/]...")
    run(args.server, args.interval)
