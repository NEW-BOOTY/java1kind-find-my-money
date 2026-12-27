#!/usr/bin/env bash
# Ensure the shared Cloudflare edge helpers (DNS forwarder + TCP relay,
# owned by the Revenue Sentinel deploy) are running. They are generic:
# the forwarder resolves edge hostnames and the relay pipes :7844 through
# the egress proxy for ANY cloudflared on this VM. Started only if absent;
# never restarted or modified if already running. (Same pattern as
# Business Launch's ensure-helpers.sh.)
# Copyright © 2026 Devin B. Royal. All Rights Reserved.
set -u
HOME="${HOME:-/home/hatch}"  # systemd services run without HOME
# tcp-relay.py needs HTTPS_PROXY to find the egress proxy. systemd
# services do not inherit it; /etc/environment carries the
# credential-free proxy definition on this VM. (Found 2026-11-20: after
# a VM replacement the relay died instantly with "HTTPS_PROXY is not
# set" when started from the tunnel unit's ExecStartPre.)
if [ -z "${HTTPS_PROXY:-}" ] && [ -f /etc/environment ]; then
  set -a; . /etc/environment; set +a
fi
SENTINEL_CF="$HOME/workspace/revenue-sentinel/deploy/cloudflared"
if ! pgrep -f "dns-forwarder.py" > /dev/null; then
  setsid nohup python3 "$SENTINEL_CF/dns-forwarder.py" \
    > "$HOME/workspace/find-my-money-live/deploy/dns-forwarder.log" 2>&1 < /dev/null &
  echo "dns-forwarder started"
fi
if ! pgrep -f "tcp-relay.py" > /dev/null; then
  setsid nohup python3 "$SENTINEL_CF/tcp-relay.py" \
    > "$HOME/workspace/find-my-money-live/deploy/tcp-relay.log" 2>&1 < /dev/null &
  echo "tcp-relay started"
fi
printf 'nameserver 127.0.0.1\n' > /tmp/resolv-fwd.conf
exit 0
# Copyright © 2026 Devin B. Royal. All Rights Reserved.
