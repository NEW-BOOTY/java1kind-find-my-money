#!/usr/bin/env bash
# FIND MY MONEY cloudflared runner (Revenue Sentinel / Business Launch
# pattern): cloudflared cannot use the egress proxy directly, so it runs
# in a mount namespace whose resolv.conf points at the local DNS forwarder
# (127.0.0.1:53), and the TCP relay pipes edge :7844 through the proxy.
# Token is read from a 600-perm file and never printed.
# Tunnel: find-my-money-vm (761011d6-0feb-45c3-a9df-a45f43d6ae26),
# ingress findmoney.java1kind.xyz -> http://127.0.0.1:3200 (set via API).
# Copyright © 2026 Devin B. Royal. All Rights Reserved.
set -euo pipefail
HOME="${HOME:-/home/hatch}"  # systemd services run without HOME
TOKEN_FILE="$HOME/workspace/find-my-money-live/deploy/tunnel-token"
CF_BIN="$HOME/workspace/bin/cloudflared"
[ -s "$TOKEN_FILE" ] || { echo "tunnel token file missing: $TOKEN_FILE"; exit 1; }
[ -x "$CF_BIN" ] || { echo "cloudflared missing: $CF_BIN"; exit 1; }
printf 'nameserver 127.0.0.1\n' > /tmp/resolv-fwd.conf
exec unshare --mount bash -c \
  'mount --bind /tmp/resolv-fwd.conf /etc/resolv.conf && exec "$0" tunnel --no-autoupdate --protocol http2 run --token "$(cat "$1")"' \
  "$CF_BIN" "$TOKEN_FILE"
# Copyright © 2026 Devin B. Royal. All Rights Reserved.
