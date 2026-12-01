#!/usr/bin/env bash
# scripts/deploy_proxmox.sh
# Idempotent deployment script for QNX Sovereign Multi-Variable Fabric
# on Proxmox Debian 12 LXC (qnx-sovereign CT 105) behind NetCaddy / Cloudflare Tunnel.

set -euo pipefail

APP_DIR="${APP_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
SERVICE_NAME="${SERVICE_NAME:-qnx-sovereign-dashboard}"
LISTEN_HOST="${LISTEN_HOST:-0.0.0.0}"
LISTEN_PORT="${LISTEN_PORT:-8080}"
DASHBOARD_MODE="${DASHBOARD_MODE:-local-sim}"
PUBLIC_URL="${PUBLIC_URL:-https://qnx-fabric.cmedia.my.id}"

echo "========================================================================"
echo "QNX SOVEREIGN MULTI-VARIABLE FABRIC — PROXMOX LXC DEPLOYMENT"
echo "App Dir  : ${APP_DIR}"
echo "Mode     : ${DASHBOARD_MODE}"
echo "Endpoint : http://${LISTEN_HOST}:${LISTEN_PORT} -> ${PUBLIC_URL}"
echo "========================================================================"

if ! command -v python3 >/dev/null 2>&1; then
    echo "[DEPLOY] Installing python3 and sqlite3 runtime packages..."
    apt-get update -y
    apt-get install -y python3 sqlite3 curl ca-certificates
fi

chmod +x "${APP_DIR}/scripts/deploy_proxmox.sh"

echo "[DEPLOY] Verifying Python 3 & SQLite WAL engine..."
python3 - <<PYEOF
import sys
from pathlib import Path
sys.path.insert(0, "${APP_DIR}/src/cognitive")
from open_variable_engine import OpenVariableEngine
db_path = Path("${APP_DIR}/sovereign_rules.db")
seed_path = Path("${APP_DIR}/profiles/open_variables.json")
eng = OpenVariableEngine(db_path=db_path, seed_path=seed_path)
print(f"[OK] SQLite WAL ready: {len(eng.get_active_variables())} vars, {len(eng.get_active_rules())} rules at {db_path}")
eng.close()
PYEOF

UNIT_PATH="/etc/systemd/system/${SERVICE_NAME}.service"
echo "[DEPLOY] Writing systemd service unit: ${UNIT_PATH}"
cat > "${UNIT_PATH}" <<EOF
[Unit]
Description=QNX Sovereign Multi-Variable Fabric — 5-Tab Autonomous AI Console
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=${APP_DIR}
ExecStart=/usr/bin/python3 ${APP_DIR}/scripts/telemetry_dashboard.py --mode ${DASHBOARD_MODE} --host ${LISTEN_HOST} --port ${LISTEN_PORT}
Restart=always
RestartSec=3
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable "${SERVICE_NAME}"
systemctl restart "${SERVICE_NAME}"
sleep 2

echo "[DEPLOY] Verifying live HTTP health on http://127.0.0.1:${LISTEN_PORT}/api/telemetry..."
curl -fsS "http://127.0.0.1:${LISTEN_PORT}/api/telemetry" | head -c 260
echo ""
echo "[PASS] ${SERVICE_NAME} is active and serving ${PUBLIC_URL}"
