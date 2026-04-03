#!/usr/bin/env python3
"""
agentpulse-server — receives telemetry from agentpulse-node instances,
stores in SQLite, serves via REST API.
"""

import sqlite3
import time
import os
from pathlib import Path
from contextlib import contextmanager

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import uvicorn

# ── config ───────────────────────────────────────────────────────────────────
DB_PATH = os.environ.get("AGENTPULSE_DB", os.path.expanduser("~/agentpulse/agentpulse.db"))
HOST = os.environ.get("AGENTPULSE_HOST", "0.0.0.0")
PORT = int(os.environ.get("AGENTPULSE_PORT", 8731))

app = FastAPI(title="agentpulse", version="0.1.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


# ── database ─────────────────────────────────────────────────────────────────
def init_db():
    Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(DB_PATH) as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS usage_events (
                id               INTEGER PRIMARY KEY AUTOINCREMENT,
                agent_name       TEXT NOT NULL,
                agent_dir        TEXT,
                model            TEXT,
                session_id       TEXT,
                input_tokens     INTEGER DEFAULT 0,
                output_tokens    INTEGER DEFAULT 0,
                cache_read_tokens  INTEGER DEFAULT 0,
                cache_write_tokens INTEGER DEFAULT 0,
                total_tokens     INTEGER DEFAULT 0,
                cost_input       REAL DEFAULT 0,
                cost_output      REAL DEFAULT 0,
                cost_cache_read  REAL DEFAULT 0,
                cost_cache_write REAL DEFAULT 0,
                cost_total       REAL DEFAULT 0,
                ts               INTEGER,
                received_at      INTEGER
            );

            CREATE TABLE IF NOT EXISTS heartbeats (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                agent_name   TEXT NOT NULL,
                gateway      TEXT,
                cpu_pct      REAL,
                ram_pct      REAL,
                ram_used_mb  INTEGER,
                ts           INTEGER,
                received_at  INTEGER
            );

            CREATE INDEX IF NOT EXISTS idx_usage_agent  ON usage_events(agent_name);
            CREATE INDEX IF NOT EXISTS idx_usage_ts     ON usage_events(ts);
            CREATE INDEX IF NOT EXISTS idx_hb_agent     ON heartbeats(agent_name);
            CREATE INDEX IF NOT EXISTS idx_hb_ts        ON heartbeats(ts);
        """)


@contextmanager
def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


# ── models ────────────────────────────────────────────────────────────────────
class UsageEvent(BaseModel):
    agent_name: str
    agent_dir: str = ""
    model: str = "unknown"
    session_id: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    total_tokens: int = 0
    cost_input: float = 0
    cost_output: float = 0
    cost_cache_read: float = 0
    cost_cache_write: float = 0
    cost_total: float = 0
    ts: int = 0


class HeartbeatEvent(BaseModel):
    agent_name: str
    gateway: str = "unknown"
    cpu_pct: float = 0
    ram_pct: float = 0
    ram_used_mb: int = 0
    ts: int = 0


# ── endpoints ─────────────────────────────────────────────────────────────────
@app.post("/ingest")
def ingest(events: list[UsageEvent]):
    now = int(time.time() * 1000)
    with get_db() as conn:
        conn.executemany("""
            INSERT INTO usage_events
              (agent_name, agent_dir, model, session_id,
               input_tokens, output_tokens, cache_read_tokens, cache_write_tokens, total_tokens,
               cost_input, cost_output, cost_cache_read, cost_cache_write, cost_total,
               ts, received_at)
            VALUES
              (:agent_name, :agent_dir, :model, :session_id,
               :input_tokens, :output_tokens, :cache_read_tokens, :cache_write_tokens, :total_tokens,
               :cost_input, :cost_output, :cost_cache_read, :cost_cache_write, :cost_total,
               :ts, :received_at)
        """, [{**e.dict(), "received_at": now} for e in events])
    return {"ok": True, "count": len(events)}


@app.post("/heartbeat")
def heartbeat(event: HeartbeatEvent):
    now = int(time.time() * 1000)
    with get_db() as conn:
        conn.execute("""
            INSERT INTO heartbeats (agent_name, gateway, cpu_pct, ram_pct, ram_used_mb, ts, received_at)
            VALUES (:agent_name, :gateway, :cpu_pct, :ram_pct, :ram_used_mb, :ts, :received_at)
        """, {**event.dict(), "received_at": now})
    return {"ok": True}


@app.get("/summary")
def summary():
    """Per-agent cost + token summary across multiple time windows."""
    now_ms = int(time.time() * 1000)
    day_ms  = 86_400_000
    week_ms = 7 * day_ms

    def query(sql: str, params: tuple = ()):
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]
        finally:
            conn.close()

    def agent_stats(since_ms: int):
        return query("""
            SELECT agent_name, model,
                   SUM(input_tokens) as input_tokens,
                   SUM(output_tokens) as output_tokens,
                   SUM(total_tokens) as total_tokens,
                   SUM(cost_total) as cost_total,
                   COUNT(*) as turns
            FROM usage_events
            WHERE ts >= ?
            GROUP BY agent_name, model
            ORDER BY cost_total DESC
        """, (now_ms - since_ms,))

    return {
        "today":    agent_stats(day_ms),
        "week":     agent_stats(week_ms),
        "all_time": query("""
            SELECT agent_name,
                   SUM(total_tokens) as total_tokens,
                   SUM(cost_total) as cost_total,
                   COUNT(*) as turns
            FROM usage_events
            GROUP BY agent_name
            ORDER BY cost_total DESC
        """),
        "heartbeats": query("""
            SELECT h.agent_name, h.gateway, h.cpu_pct, h.ram_pct, h.ram_used_mb, h.ts
            FROM heartbeats h
            INNER JOIN (
                SELECT agent_name, MAX(ts) as max_ts
                FROM heartbeats GROUP BY agent_name
            ) latest ON h.agent_name = latest.agent_name AND h.ts = latest.max_ts
        """),
        "recent": query("""
            SELECT agent_name, model, total_tokens, cost_total, session_id, ts
            FROM usage_events
            ORDER BY ts DESC LIMIT 20
        """),
        "server_ts": now_ms,
    }


@app.get("/health")
def health():
    return {"ok": True, "ts": int(time.time() * 1000)}


# ── main ──────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    init_db()
    print(f"[server] agentpulse listening on {HOST}:{PORT}")
    print(f"[server] database: {DB_PATH}")
    uvicorn.run(app, host=HOST, port=PORT, log_level="warning")
