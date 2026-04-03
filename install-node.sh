#!/usr/bin/env bash
# agentpulse node installer
# Clones the repo, installs deps, writes config, sets up systemd service.
#
# Usage:
#   curl -sSL https://raw.githubusercontent.com/ortegarod/agentpulse/main/install-node.sh | \
#     AGENT_NAME=my-agent SERVER_URL=http://YOUR_SERVER_IP:8731 bash
#
# Or run interactively (will prompt for missing values):
#   bash install-node.sh

set -euo pipefail

REPO_URL="https://github.com/ortegarod/agentpulse.git"
INSTALL_DIR="${INSTALL_DIR:-$HOME/agentpulse}"
SERVICE_NAME="agentpulse-node"

# ── collect config ────────────────────────────────────────────────────────────
if [ -z "${AGENT_NAME:-}" ]; then
  read -rp "Agent name (e.g. agent-1, worker, finance-bot): " AGENT_NAME
fi
if [ -z "${SERVER_URL:-}" ]; then
  read -rp "agentpulse server URL (e.g. http://1.2.3.4:8731): " SERVER_URL
fi

echo ""
echo "Installing agentpulse-node"
echo "  Agent:  $AGENT_NAME"
echo "  Server: $SERVER_URL"
echo "  Dir:    $INSTALL_DIR"
echo ""

# ── clone or update ───────────────────────────────────────────────────────────
if [ -d "$INSTALL_DIR/.git" ]; then
  echo "[1/4] Updating existing repo..."
  git -C "$INSTALL_DIR" pull --quiet
else
  echo "[1/4] Cloning repo..."
  git clone --quiet "$REPO_URL" "$INSTALL_DIR"
fi

# ── install python deps ───────────────────────────────────────────────────────
echo "[2/4] Installing Python dependencies..."
pip install --quiet requests psutil

# ── write config.env ─────────────────────────────────────────────────────────
echo "[3/4] Writing config..."
cat > "$INSTALL_DIR/node/config.env" <<EOF
AGENTPULSE_AGENT_NAME=$AGENT_NAME
AGENTPULSE_SERVER_URL=$SERVER_URL
EOF
echo "  Config written to $INSTALL_DIR/node/config.env"

# ── systemd service ───────────────────────────────────────────────────────────
echo "[4/4] Installing systemd service..."

SERVICE_FILE="/etc/systemd/system/${SERVICE_NAME}.service"
PYTHON_BIN=$(which python3)

sudo tee "$SERVICE_FILE" > /dev/null <<EOF
[Unit]
Description=agentpulse node — OpenClaw telemetry collector
After=network.target

[Service]
Type=simple
User=$USER
WorkingDirectory=$INSTALL_DIR
EnvironmentFile=$INSTALL_DIR/node/config.env
ExecStart=$PYTHON_BIN $INSTALL_DIR/node/node.py
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable --now "$SERVICE_NAME"

echo ""
echo "Done! agentpulse-node is running as a systemd service."
echo ""
echo "  Status:  sudo systemctl status $SERVICE_NAME"
echo "  Logs:    journalctl -u $SERVICE_NAME -f"
echo "  Config:  $INSTALL_DIR/node/config.env"
