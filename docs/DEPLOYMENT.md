# Production Deployment Guide (Linux VPS)

## 1. Server Requirements
- Ubuntu 24.04 LTS (2+ vCPU, 2-4 GB RAM)
- Python 3.12
- PostgreSQL 15+
- Redis 7+
- Nginx + Certbot (Let's Encrypt HTTPS)

## 2. Database & Redis Setup
```bash
sudo apt update && sudo apt install -y python3.12 python3.12-venv postgresql postgresql-contrib redis-server nginx certbot python3-certbot-nginx
sudo -u postgres psql -c "CREATE USER smartprint_user WITH PASSWORD 'STRONG_DB_PASSWORD';"
sudo -u postgres psql -c "CREATE DATABASE smartprint_qr OWNER smartprint_user;"
```

## 3. Application Setup
```bash
sudo mkdir -p /opt/smartprint_qr
# Copy repository files to /opt/smartprint_qr
cd /opt/smartprint_qr
python3.12 -m venv .venv
.venv/bin/pip install -r requirements-prod.txt
cp .env.example .env
# Edit .env:
#   DJANGO_DEBUG=False
#   DJANGO_SECRET_KEY=<64-char random secret>
#   DJANGO_ALLOWED_HOSTS=print.yourdomain.com
#   DJANGO_CSRF_TRUSTED_ORIGINS=https://print.yourdomain.com
#   SITE_BASE_URL=https://print.yourdomain.com
#   DATABASE_URL=postgresql://smartprint_user:STRONG_DB_PASSWORD@127.0.0.1:5432/smartprint_qr
#   USE_SQLITE_FALLBACK=False
#   CELERY_TASK_ALWAYS_EAGER=False
#   SECURE_SSL_REDIRECT=True
#   SESSION_COOKIE_SECURE=True
#   CSRF_COOKIE_SECURE=True
#   ALLOW_RAZORPAY_TEST_SIMULATOR=False
#   RAZORPAY_KEY_ID=rzp_live_...
#   RAZORPAY_KEY_SECRET=...
#   RAZORPAY_WEBHOOK_SECRET=...
```

## 4. Migrations, Static Files & Superuser
```bash
DJANGO_SETTINGS_MODULE=config.settings.prod .venv/bin/python manage.py migrate
DJANGO_SETTINGS_MODULE=config.settings.prod .venv/bin/python manage.py collectstatic --noinput
DJANGO_SETTINGS_MODULE=config.settings.prod .venv/bin/python manage.py createsuperuser
DJANGO_SETTINGS_MODULE=config.settings.prod .venv/bin/python manage.py check --deploy
```

## 5. Enable Systemd Services & HTTPS
```bash
sudo cp deploy/systemd/*.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now smartprint-gunicorn smartprint-celery smartprint-celerybeat

sudo cp deploy/nginx/smartprint_qr.conf /etc/nginx/sites-available/smartprint_qr.conf
sudo ln -s /etc/nginx/sites-available/smartprint_qr.conf /etc/nginx/sites-enabled/
sudo nginx -t && sudo systemctl reload nginx
sudo certbot --nginx -d print.yourdomain.com
```

## 6. Automated PostgreSQL Backups
```bash
sudo chmod +x /opt/smartprint_qr/deploy/scripts/backup_postgres.sh
# Add daily cron at 02:30 AM:
# 30 2 * * * /opt/smartprint_qr/deploy/scripts/backup_postgres.sh >> /var/log/smartprint_backup.log 2>&1
```

## 7. Vercel Serverless Deployment Notes (Optional Cloud Preview)

- `requirements.txt` contains **only** web backend dependencies (`PySide6`, `PyInstaller`, `pywin32`, `pytest`, and PyMuPDF 2.x ML packages are excluded via `requirements-desktop.txt` and `.vercelignore`) so the serverless function stays well under Vercel's size limit.
- In Vercel Project Settings → Environment Variables, set `DJANGO_SECRET_KEY`, `DATABASE_URL` (external PostgreSQL such as Neon/Supabase/RDS), `SITE_BASE_URL`, `CELERY_TASK_ALWAYS_EAGER=True`, and your Razorpay keys.
- Note that Vercel Serverless uses ephemeral `/tmp` storage and has no background Celery worker; for full persistent private document storage, scheduled auto-deletion, and Celery workers, deploy on a Linux VPS using steps 1–6 above.

