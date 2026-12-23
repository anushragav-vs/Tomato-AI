# Tomato AI Platform — Single-VM Ubuntu 24.04 Deployment Guide

Deploys the existing 6-service Docker Compose stack behind **Caddy** for automatic Let's Encrypt HTTPS on a single domain (`https://YOUR_DOMAIN`).

---

## 1. VM Requirements
- **OS**: Ubuntu 24.04 LTS (64-bit)
- **Specs**: 4 vCPU, 8 GB RAM, ≥ 40 GB SSD
- **Estimated Memory**: ~1.3–2.0 GB typical, ~4.6 GB peak across all 6 containers + Caddy + OS.

## 2. DNS Setup
Create one DNS **A** record pointing your domain to the VM's public IPv4 address:
```text
TYPE  NAME                VALUE
A     tomato.example.com  <VM_PUBLIC_IP>
```
Verify propagation before starting Caddy: `dig +short tomato.example.com`.

## 3. Firewall Configuration (UFW)
Allow only SSH, HTTP (for Let's Encrypt challenge & redirect), and HTTPS. Ports `3000`, `5432`, `6379`, and `8000` remain closed publicly.
```bash
sudo ufw default deny incoming
sudo ufw default allow outgoing
sudo ufw allow 22/tcp
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw allow 443/udp
sudo ufw enable
sudo ufw status
```

## 4. Install Docker Engine & Caddy
```bash
# Docker Engine + Compose plugin
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker "$USER"
newgrp docker

# Caddy reverse proxy
sudo apt-get update
sudo apt-get install -y debian-keyring debian-archive-keyring apt-transport-https curl
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | sudo gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' | sudo tee /etc/apt/sources.list.d/caddy-stable.list
sudo apt-get update && sudo apt-get install -y caddy
```

## 5. Clone Repository & Configure `.env`
```bash
git clone https://github.com/anushragav-vs/Tomato-AI.git
cd Tomato-AI
cp .env.example .env
```

Generate strong random secrets (never reuse dev defaults):
```bash
openssl rand -hex 32   # use for POSTGRES_PASSWORD
openssl rand -hex 32   # use for SECRET_KEY
openssl rand -hex 32   # use for ADMIN_API_KEY
```

Set these required values in `.env`:
```ini
APP_ENV=production
POSTGRES_USER=tomato
POSTGRES_PASSWORD=<GENERATED_PASSWORD>
POSTGRES_DB=tomato_ai

SECRET_KEY=<GENERATED_SECRET_KEY>
ADMIN_API_KEY=<GENERATED_ADMIN_API_KEY>

ENABLE_EVAL_HOOKS=true
ALLOW_MOCK_PROVIDERS=false
ALLOW_MOCK_FALLBACK=false
REDIS_FALLBACK_IN_MEMORY=false

GEMINI_API_KEY=<YOUR_GEMINI_KEY>
GROQ_API_KEY=<YOUR_GROQ_KEY>
GEMINI_MODEL=gemini-flash-latest
GROQ_MODEL=openai/gpt-oss-120b

CORS_ORIGINS=https://tomato.example.com
NEXT_PUBLIC_API_URL=https://tomato.example.com
```
Lock down `.env` permissions: `chmod 600 .env`.

## 6. Build & Launch the 6-Service Stack
```bash
docker compose --env-file .env \
  -f infrastructure/docker-compose.yml \
  -f infrastructure/docker-compose.prod.yml \
  up -d --build
```
Confirm all 6 containers are healthy (and `postgres`/`redis` expose no host ports):
```bash
docker compose --env-file .env \
  -f infrastructure/docker-compose.yml \
  -f infrastructure/docker-compose.prod.yml \
  ps
```

## 7. Configure Caddy (Automatic HTTPS + Server-Side Admin Key)
Generate the dashboard Basic Auth bcrypt hash:
```bash
caddy hash-password --plaintext 'YOUR_STRONG_DASHBOARD_PASSWORD'
```
Copy `infrastructure/Caddyfile` to `/etc/caddy/Caddyfile`, replace `{$TOMATO_DOMAIN}`, `{$BASIC_AUTH_USER}`, `{$BASIC_AUTH_HASH}`, and `{$ADMIN_API_KEY}` (or set them in `/etc/caddy/caddy.env` via systemd `EnvironmentFile`), then validate and reload:
```bash
sudo caddy validate --config /etc/caddy/Caddyfile
sudo systemctl reload caddy
```

**Security Note on Admin Auth**:
- Public routes: `/health`, `/ready`, `/api/eval/*`, and `/v1/*` (Bearer `sk-tomato-*` auth enforced by FastAPI).
- Protected routes: `/api/*` and `/*` (dashboard) require Caddy Basic Auth. Caddy injects `X-Admin-Key` server-side so the key is **never exposed to browser JavaScript**, while FastAPI's constant-time `verify_admin_key` remains strictly enforced in `APP_ENV=production`.
- Note: Any client calling `/api/*` directly without going through Caddy must supply `X-Admin-Key`.

## 8. Health Checks & Verification
```bash
curl -fsS https://tomato.example.com/health
curl -fsS https://tomato.example.com/ready
curl -fsS https://tomato.example.com/api/eval/providers
```

## 9. Backup & Recovery
Daily PostgreSQL backup via cron (`crontab -e`):
```cron
0 2 * * * docker exec tomato-postgres pg_dump -U tomato tomato_ai | gzip > /backups/tomato_$(date +\%F).sql.gz
```
Restore from backup:
```bash
gunzip -c /backups/tomato_YYYY-MM-DD.sql.gz | docker exec -i tomato-postgres psql -U tomato tomato_ai
```
Redis AOF persistence (`--appendonly yes`) is stored on the `redisdata` named volume. **Never** run `docker compose down -v` in production.

## 10. Updating & Restarting Services
```bash
git pull origin main
docker compose --env-file .env \
  -f infrastructure/docker-compose.yml \
  -f infrastructure/docker-compose.prod.yml \
  up -d --build
```
View logs without exposing secrets:
```bash
docker compose -f infrastructure/docker-compose.yml logs -f --tail 100 backend trace-worker eval-worker
```
