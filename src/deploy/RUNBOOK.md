# FIND MY MONEY™ — Operations Runbook
## DEP-001 | findmoney.java1kind.xyz

Copyright © Devin B. Royal. All Rights Reserved.

---

## 1. Architecture Overview

```
Internet
   │ HTTPS (Cloudflare manages TLS)
   ▼
Cloudflare Edge (CDN + DDoS + WAF)
   │ Cloudflare Tunnel (encrypted, no inbound firewall ports)
   ▼
cloudflared daemon (macOS launchd: com.java1kind.findmoney-tunnel)
   │ http://127.0.0.1:3000 (loopback only, never internet-exposed)
   ▼
uvicorn / FastAPI app (macOS launchd: com.java1kind.findmoney)
   │
   ▼
SQLite database: /Volumes/INTELLECTUAL-PROPERTY/Find-Money/find-my-money/data/find_my_money.db
```

**Key facts:**
- The app binds to `127.0.0.1:3000` — **never** to a public interface.
- Cloudflare Tunnel carries all public traffic. No firewall rules need to be opened.
- TLS is terminated by Cloudflare. `FMM_COOKIE_SECURE=1` ensures cookies are HTTPS-only.
- The existing `find-my-money` tunnel (ID: `1d363f3a-0a00-465b-9541-12a2d02188ba`) is already
  provisioned and active in the Cloudflare account.
- DNS for `findmoney.java1kind.xyz` already resolves to Cloudflare IPs (`104.21.23.158`, `172.67.212.78`).
- A tunnel CNAME DNS record mapping `findmoney.java1kind.xyz` to the tunnel must be verified/set in
  the Cloudflare dashboard if not already active.

---

## 2. Installation

### Prerequisites
- macOS with `/Volumes/INTELLECTUAL-PROPERTY` mounted.
- Python 3.11+ (system or MacPorts — `python3 --version`).
- `cloudflared` installed at `/opt/local/bin/cloudflared` (already present, v2026.9.1).
- Tunnel credential file at `~/.cloudflared/1d363f3a-0a00-465b-9541-12a2d02188ba.json`
  (obtain once with: `cloudflared tunnel token --cred-file ~/.cloudflared/1d363f3a-0a00-465b-9541-12a2d02188ba.json find-my-money`).

### First-time setup

```bash
cd /Volumes/INTELLECTUAL-PROPERTY/Find-Money/find-my-money

# 1. Create virtual environment and install pinned dependencies
python3 -m venv .venv
.venv/bin/pip install -r requirements.lock

# 2. Create the data directory (if not present)
mkdir -p data
chmod 700 data

# 3. Generate application secret (run ONCE — save the output in a password manager)
python3 -c "import secrets; print(secrets.token_urlsafe(48))"
# → paste the result into deploy/fmm.env.template as FMM_SECRET_KEY,
#   then set it in the launchd plist EnvironmentVariables dict.

# 4. Verify the database initialises cleanly
FMM_COOKIE_SECURE=1 .venv/bin/python -c "from app import db; db.init_db(); print('DB OK')"

# 5. Run all tests
.venv/bin/python -m pytest tests/ -q
# Expected: 67 passed

# 6. Seed demo scenario (optional smoke test)
.venv/bin/python -m app.cli seed-demo
.venv/bin/python -m app.cli verify-audit
```

---

## 3. Environment Variables

| Variable | Required | Default | Description |
|---|---|---|---|
| `FMM_HOST` | No | `127.0.0.1` | Bind address — **never change to 0.0.0.0** |
| `FMM_PORT` | No | `3000` | Listen port |
| `FMM_DATA_DIR` | No | `./data` | Directory for database and secret key file |
| `FMM_DB_PATH` | No | `$FMM_DATA_DIR/find_my_money.db` | Explicit database path |
| `FMM_SECRET_KEY` | **Yes for prod** | auto-generated | Session signing key — generate once, store securely |
| `FMM_SESSION_TTL_HOURS` | No | `24` | Session lifetime in hours |
| `FMM_COOKIE_SECURE` | **Yes for prod** | `0` | **Set to `1` for any HTTPS deployment** |
| `FMM_ALLOW_PRIVATE_CONNECTORS` | No | `0` | Leave `0` unless you have a local trusted ledger |

Set these in the launchd plist `EnvironmentVariables` dict (see `deploy/com.java1kind.findmoney.plist`).

---

## 4. Secrets Management

1. **Session secret key** (`FMM_SECRET_KEY`):
   - Generate once: `python3 -c "import secrets; print(secrets.token_urlsafe(48))"`
   - Store in a password manager (1Password, etc.) and in the launchd plist.
   - If unset, the app auto-generates a key in `data/.secret_key` — this works but means
     all sessions are invalidated on any deployment that changes `FMM_DATA_DIR`.
   - **Rotate** by setting a new value in the plist and restarting the app — all active
     sessions are invalidated (users must log in again).

2. **Cloudflare Tunnel credential** (`~/.cloudflared/1d363f3a-*.json`):
   - Contains the tunnel's service token — treat as a credential.
   - Path is `~/.cloudflared/` with mode 0700 (already correct).
   - **Never commit** this file.

3. **Database file** (`data/find_my_money.db`):
   - Contains all financial records, password hashes, and session tokens.
   - Automatically chmod'd to 0600 by the application.
   - Back up regularly (see Section 7).
   - **Never commit** this file — `.gitignore` already covers `data/`.

---

## 5. Startup and Shutdown

### Install launchd agents (run once per machine)

```bash
# Application
cp deploy/com.java1kind.findmoney.plist ~/Library/LaunchAgents/
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.java1kind.findmoney.plist

# Cloudflare Tunnel
cp deploy/com.java1kind.findmoney-tunnel.plist ~/Library/LaunchAgents/
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.java1kind.findmoney-tunnel.plist
```

### Start

```bash
launchctl kickstart gui/$(id -u)/com.java1kind.findmoney
launchctl kickstart gui/$(id -u)/com.java1kind.findmoney-tunnel
```

### Stop

```bash
launchctl kill SIGTERM gui/$(id -u)/com.java1kind.findmoney
launchctl kill SIGTERM gui/$(id -u)/com.java1kind.findmoney-tunnel
```

### Restart (graceful)

```bash
launchctl kickstart -k gui/$(id -u)/com.java1kind.findmoney
```

### Status check

```bash
# Is the app running?
curl -s http://127.0.0.1:3000/health | python3 -m json.tool

# Is the tunnel connected?
cloudflared tunnel info find-my-money

# Is the public endpoint responding?
curl -s https://findmoney.java1kind.xyz/health | python3 -m json.tool
```

### Remove agents

```bash
launchctl bootout gui/$(id -u)/com.java1kind.findmoney
launchctl bootout gui/$(id -u)/com.java1kind.findmoney-tunnel
rm ~/Library/LaunchAgents/com.java1kind.findmoney.plist
rm ~/Library/LaunchAgents/com.java1kind.findmoney-tunnel.plist
```

---

## 6. Monitoring

### Log files

```bash
# Application logs
tail -f /Volumes/INTELLECTUAL-PROPERTY/Find-Money/find-my-money/logs/fmm.log

# Tunnel logs
tail -f /Volumes/INTELLECTUAL-PROPERTY/Find-Money/find-my-money/logs/tunnel.log
```

### Health endpoint

```bash
curl https://findmoney.java1kind.xyz/health
# Expected: {"status":"healthy","version":"1.1.1","copyright":"..."}
```

### Audit chain verification

```bash
.venv/bin/python -m app.cli verify-audit
# Expected: audit chain: OK
```

### Process check

```bash
pgrep -la uvicorn | grep findmoney || echo "app not running"
pgrep -la cloudflared | grep find-my-money || echo "tunnel not running"
```

---

## 7. Backup Scheduling

### Manual backup

```bash
cd /Volumes/INTELLECTUAL-PROPERTY/Find-Money/find-my-money
./deploy/backup.sh
# Creates: data/backups/find_my_money_YYYYMMDD_HHMMSS.db
# Verifies: SQLite integrity + audit chain
```

### Scheduled backup (cron)

```bash
# Open crontab
crontab -e

# Add daily backup at 2:00 AM
0 2 * * * /Volumes/INTELLECTUAL-PROPERTY/Find-Money/find-my-money/deploy/backup.sh >> /Volumes/INTELLECTUAL-PROPERTY/Find-Money/find-my-money/logs/backup.log 2>&1
```

Backups are retained for 30 days and then automatically pruned by `backup.sh`.

---

## 8. Restoration

```bash
# 1. Stop the application
launchctl kill SIGTERM gui/$(id -u)/com.java1kind.findmoney

# 2. Identify the backup to restore
ls -lt /Volumes/INTELLECTUAL-PROPERTY/Find-Money/find-my-money/data/backups/

# 3. Verify backup integrity before restoring
sqlite3 /path/to/backup.db "PRAGMA integrity_check;"
.venv/bin/python -m app.cli verify-audit --db /path/to/backup.db

# 4. Replace live database
cp data/find_my_money.db data/find_my_money.db.pre-restore-$(date +%Y%m%d%H%M%S)
cp /path/to/backup.db data/find_my_money.db
chmod 600 data/find_my_money.db

# 5. Verify restored database
.venv/bin/python -m app.cli verify-audit
# Expected: audit chain: OK

# 6. Restart application
launchctl kickstart -k gui/$(id -u)/com.java1kind.findmoney
```

---

## 9. Release Updates

```bash
cd /Volumes/INTELLECTUAL-PROPERTY/Find-Money/find-my-money

# 1. Back up the database
./deploy/backup.sh

# 2. Pull latest code (once remote is configured)
git pull origin main

# 3. Update dependencies if requirements.lock changed
.venv/bin/pip install -r requirements.lock

# 4. Run tests
.venv/bin/python -m pytest tests/ -q
# Must be: N passed, 0 failed

# 5. Restart application
launchctl kickstart -k gui/$(id -u)/com.java1kind.findmoney

# 6. Verify health
curl -s http://127.0.0.1:3000/health
```

---

## 10. Rollback Procedures

```bash
# 1. Identify the last known-good commit
git log --oneline

# 2. Stop the app
launchctl kill SIGTERM gui/$(id -u)/com.java1kind.findmoney

# 3. Back up current database
cp data/find_my_money.db data/find_my_money.db.rollback-$(date +%Y%m%d%H%M%S)

# 4. Check out previous version
git checkout v1.1.1   # or specific commit SHA

# 5. Reinstall exact dependencies for that version
.venv/bin/pip install -r requirements.lock

# 6. Run tests on rolled-back version
.venv/bin/python -m pytest tests/ -q

# 7. Restart
launchctl kickstart -k gui/$(id -u)/com.java1kind.findmoney

# 8. Verify
curl -s http://127.0.0.1:3000/health
```

---

## 11. Incident Response

### App not responding

```bash
# Check process
pgrep -la uvicorn | grep find
# Check logs
tail -50 logs/fmm.log
# Restart
launchctl kickstart -k gui/$(id -u)/com.java1kind.findmoney
```

### Tunnel not connecting

```bash
# Check status
cloudflared tunnel info find-my-money
# Check logs
tail -50 logs/tunnel.log
# Restart tunnel
launchctl kickstart -k gui/$(id -u)/com.java1kind.findmoney-tunnel
# Verify credential file exists
ls -la ~/.cloudflared/1d363f3a-0a00-465b-9541-12a2d02188ba.json
```

### Database integrity concern

```bash
# Verify live database
sqlite3 data/find_my_money.db "PRAGMA integrity_check;"
.venv/bin/python -m app.cli verify-audit
# If broken: restore from last known-good backup (see Section 8)
```

### Suspected security incident

1. Stop the application immediately: `launchctl kill SIGTERM gui/$(id -u)/com.java1kind.findmoney`
2. Preserve logs: `cp -r logs/ logs-incident-$(date +%Y%m%d%H%M%S)/`
3. Preserve database: `cp data/find_my_money.db data/find_my_money.db.incident-$(date +%Y%m%d%H%M%S)`
4. Review audit log: query `SELECT * FROM audit_log ORDER BY seq DESC LIMIT 100`
5. Rotate `FMM_SECRET_KEY` (invalidates all active sessions).
6. Review for unauthorized cross-tenant access in the audit log.

### Login locked out (too many failures)

Failures clear automatically after 15 minutes. To clear immediately:
```bash
sqlite3 data/find_my_money.db "DELETE FROM login_attempts WHERE email='user@example.com';"
```

---

## 12. Pre-Deployment Checklist

Before the first public deployment:

- [ ] Tunnel credential file exists: `~/.cloudflared/1d363f3a-0a00-465b-9541-12a2d02188ba.json`
- [ ] DNS CNAME `findmoney.java1kind.xyz` → tunnel UUID active in Cloudflare dashboard
- [ ] `FMM_COOKIE_SECURE=1` set in launchd plist
- [ ] `FMM_SECRET_KEY` set in launchd plist (not relying on auto-generated file)
- [ ] `FMM_HOST=127.0.0.1` confirmed (never `0.0.0.0`)
- [ ] `data/` directory has mode 700: `chmod 700 data`
- [ ] `curl https://findmoney.java1kind.xyz/health` returns `{"status":"healthy"}`
- [ ] `cloudflared` updated to v2026.10.7+ (currently on 2026.9.1)
- [ ] Backup scheduled in cron
- [ ] Secret key stored in password manager
- [ ] All 67 tests passing on the deployment machine

---

## 13. Required External Credentials

| Credential | Where needed | Status |
|---|---|---|
| Cloudflare Tunnel credential JSON | `~/.cloudflared/1d363f3a-*.json` | **Must be obtained from Cloudflare dashboard** |
| Cloudflare Tunnel DNS CNAME | Cloudflare DNS dashboard | **Must be verified/created** |
| `FMM_SECRET_KEY` | launchd plist env | Generate locally, no third-party needed |
| SMTP credentials (optional) | `FMM_SMTP_HOST/USER/PASSWORD/FROM` | Required for password-reset emails and team invite emails. Works without (links returned in flash for out-of-band sharing). |

## 14. cloudflared Update

The current deployment uses cloudflared v2026.9.1. Cloudflare recommends v2026.10.7+.

To update (requires sudo):
```bash
sudo port upgrade cloudflared
# Then restart the tunnel service:
sudo launchctl kickstart -k system/com.cloudflare.cloudflared
```

---

*Copyright © Devin B. Royal. All Rights Reserved.*  
*DEP-001 | FIND MY MONEY™ v1.1.1 | findmoney.java1kind.xyz*
