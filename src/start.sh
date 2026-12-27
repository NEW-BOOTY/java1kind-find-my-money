#!/bin/sh
# FIND MY MONEY - no-Docker start (primary path).
# Copyright (c) Devin B. Royal. All Rights Reserved.
set -e
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
  python3 -m venv .venv
fi
.venv/bin/pip install -q -r requirements.txt
echo "FIND MY MONEY starting on http://${FMM_HOST:-127.0.0.1}:${FMM_PORT:-3000}"
exec .venv/bin/python -m app.web.app
