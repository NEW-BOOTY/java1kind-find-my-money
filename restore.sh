#!/usr/bin/env bash
# FIND MY MONEY — VM restore script.
# Copyright © 2026 Devin B. Royal. All Rights Reserved.
#
# Why this exists: /etc/systemd/system does NOT persist across VM
# replacements, so the find-my-money units vanish on every wipe (the same
# failure mode the quotiesai fleet watchdog was built for). This script is
# idempotent: if the app is active and healthy AND the Cloudflare tunnel
# (find-my-money-vm -> findmoney.java1kind.xyz) is active, it does
# nothing; otherwise it reinstalls the missing units from ./units/,
# enables and starts them, and verifies the local health endpoint.
# The tunnel token lives in ./deploy/tunnel-token (0600) and persists
# with the workspace; it is never printed.
set -u
OPS="$(cd "$(dirname "$0")" && pwd)"
APP_UNIT_SRC="$OPS/units/find-my-money.service"
APP_UNIT_DST="/etc/systemd/system/find-my-money.service"
TUN_UNIT_SRC="$OPS/units/find-my-money-tunnel.service"
TUN_UNIT_DST="/etc/systemd/system/find-my-money-tunnel.service"
HEALTH="http://127.0.0.1:3200/health"

healthy() {
  systemctl is-active --quiet find-my-money.service || return 1
  systemctl is-active --quiet find-my-money-tunnel.service || return 1
  # The tunnel is useless without the shared edge relay (127.0.0.1:7844);
  # a running-but-disconnected cloudflared still shows "active".
  pgrep -f "tcp-relay[.]py" > /dev/null || return 1
  [ "$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "$HEALTH")" = "200" ] || return 1
  # Local-only health once let a dead-edge tunnel pass as healthy for
  # hours (2026-11-20, public 1033 while local checks were green), so
  # the public endpoint is part of health too.
  [ "$(curl -s -o /dev/null -w '%{http_code}' --max-time 15 "https://findmoney.java1kind.xyz/health")" = "200" ]
}

if healthy; then
  echo "find-my-money: already healthy, no action"
  exit 0
fi

echo "find-my-money: restoring"
[ -f "$APP_UNIT_DST" ] || cp "$APP_UNIT_SRC" "$APP_UNIT_DST"
[ -f "$TUN_UNIT_DST" ] || cp "$TUN_UNIT_SRC" "$TUN_UNIT_DST"
systemctl daemon-reload
systemctl enable find-my-money.service > /dev/null 2>&1
systemctl enable find-my-money-tunnel.service > /dev/null 2>&1
systemctl is-active --quiet find-my-money.service || systemctl restart find-my-money.service
# Heal the tunnel path explicitly: ensure the edge helpers (incl. the
# TCP relay) are up, then (re)start the tunnel if it is down OR if the
# public endpoint is failing while the unit claims active.
"$OPS/deploy/ensure-helpers.sh" || true
if ! systemctl is-active --quiet find-my-money-tunnel.service; then
  systemctl restart find-my-money-tunnel.service
elif [ "$(curl -s -o /dev/null -w '%{http_code}' --max-time 15 "https://findmoney.java1kind.xyz/health")" != "200" ]; then
  echo "find-my-money: tunnel active but public health failing — restarting tunnel"
  systemctl restart find-my-money-tunnel.service
fi

for i in $(seq 1 20); do
  if healthy; then
    echo "find-my-money: restored, local health OK"
    exit 0
  fi
  sleep 2
done

echo "find-my-money: RESTORE FAILED — app: $(systemctl is-active find-my-money.service 2>&1), tunnel: $(systemctl is-active find-my-money-tunnel.service 2>&1)"
exit 1
# Copyright © 2026 Devin B. Royal. All Rights Reserved.
