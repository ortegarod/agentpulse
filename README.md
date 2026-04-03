# agentpulse

Real-time token usage and fleet monitoring for [OpenClaw](https://openclaw.ai) agents across multiple VPS nodes.

```
┌──────────────────────────────────────────────────────┐
│  Fleet — Today                                       │
├───────────┬─────────┬────────────┬────────┬──────────┤
│ Agent     │ Gateway │ Model(s)   │ Tokens │ Cost     │
├───────────┼─────────┼────────────┼────────┼──────────┤
│ agent-1   │ ● up    │ sonnet     │ 1.2M   │ $2.14    │
│ agent-2   │ ● up    │ opus       │ 890K   │ $8.90    │
│ agent-3   │ ◌ stale │ sonnet     │ 340K   │ $0.71    │
├───────────┼─────────┼────────────┼────────┼──────────┤
│ TOTAL     │         │            │ 2.43M  │ $11.75   │
└───────────┴─────────┴────────────┴────────┴──────────┘
```

## How it works

```
Each agent VPS           Central server          Your machine
  agentpulse-node  →→→  agentpulse-server  ←←←  pulse (CLI)
  (node/node.py)        (server/server.py)        (cli/pulse.py)
```

- **node** — tails `~/.openclaw/agents/*/sessions/*.jsonl` for new usage events, ships to the server every few seconds. Also sends gateway status + system stats (CPU, RAM) every 30s. Runs as a systemd service.
- **server** — FastAPI + SQLite. Receives events from all nodes, stores everything, serves a `/summary` endpoint.
- **pulse** — CLI you run from anywhere on your network. Live-redraws every few seconds showing token usage, costs, gateway status, and recent events across all agents.

## Quick start

### 1. Server (one VPS — your central collector)

```bash
git clone https://github.com/ortegarod/agentpulse
cd agentpulse/server
pip install -r requirements.txt

# optional: configure via env or edit config.env.example → config.env
cp config.env.example config.env  # edit as needed

python3 server.py
# listening on :8731
```

### 2. Node (each agent VPS — one-liner install)

```bash
curl -sSL https://raw.githubusercontent.com/ortegarod/agentpulse/main/install-node.sh | \
  AGENT_NAME=my-agent SERVER_URL=http://YOUR_SERVER_IP:8731 bash
```

Or manually:

```bash
git clone https://github.com/ortegarod/agentpulse
cd agentpulse/node

pip install -r requirements.txt

cp config.env.example config.env
# edit config.env: set AGENTPULSE_AGENT_NAME and AGENTPULSE_SERVER_URL

python3 node.py
```

On first run the node backfills all existing session history, then tails new events in real-time.

### 3. CLI (your machine — watch the fleet live)

```bash
git clone https://github.com/ortegarod/agentpulse
cd agentpulse/cli
pip install -r requirements.txt

python3 pulse.py --server http://YOUR_SERVER_IP:8731
```

Or set the env var so you don't have to type it every time:

```bash
export AGENTPULSE_SERVER_URL=http://YOUR_SERVER_IP:8731
python3 pulse.py
```

## Configuration

All config is via environment variables or a `config.env` file. See `node/config.env.example` and `server/config.env.example`.

### Node

| Variable | Default | Description |
|----------|---------|-------------|
| `AGENTPULSE_AGENT_NAME` | hostname | Name shown in dashboard |
| `AGENTPULSE_SERVER_URL` | `http://localhost:8731` | Central server URL |
| `AGENTPULSE_GATEWAY_PORT` | `18789` | OpenClaw gateway port to health-check |
| `AGENTPULSE_SHIP_INTERVAL` | `5` | Seconds between data ships |

### Server

| Variable | Default | Description |
|----------|---------|-------------|
| `AGENTPULSE_HOST` | `0.0.0.0` | Bind address |
| `AGENTPULSE_PORT` | `8731` | Listen port |
| `AGENTPULSE_DB` | `~/agentpulse/agentpulse.db` | SQLite path |

## API

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/ingest` | POST | Receive usage events from nodes |
| `/heartbeat` | POST | Receive gateway + system stats |
| `/summary` | GET | Per-agent breakdown (today / week / all-time + recent events) |
| `/health` | GET | Server health check |

## Security

agentpulse is designed to run on a **private network** (e.g. Tailscale). The server has no built-in authentication. Bind it to your private network interface and keep port 8731 off the public internet.

## Roadmap

- [ ] `install-server.sh` one-liner
- [ ] Alerts (cost threshold, gateway down notification)
- [ ] Per-session drill-down in CLI
- [ ] Web UI
- [ ] Multi-tenant support (manage other people's fleets)
- [ ] Rust rewrite of node daemon for zero-dependency binary

## License

MIT
