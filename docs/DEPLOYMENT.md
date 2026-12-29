# Panduan Deployment Produksi GIRAS (Indonesia)

Panduan ini mencakup cara menjalankan **GIRAS Backend (Django 6.1 + Gunicorn + MySQL 8.0 + Redis 7)** bersama **GIRAS Frontend (React 19 + Nginx)** di server produksi (VPS Indonesia / GCP `asia-southeast2` Jakarta / DigitalOcean Singapore).

---

## 1. Rekomendasi Spesifikasi Server Awal

- **Region**: Jakarta (`asia-southeast2`) atau Singapura (latensi rendah untuk peserta Indonesia).
- **Minimal VPS**: 2 vCPU, 4 GB RAM, 40 GB SSD (cukup untuk ratusan peserta tryout serentak dengan `GUNICORN_WORKERS=3`, `GUNICORN_THREADS=2`).
- **Software di Host**: Docker Engine 24+ & Docker Compose v2 (`docker compose version`).
- **Struktur Direktori**:
  ```text
  /opt/giras/
  ├── giras-backend/
  └── giras-frontend/
  ```

---

## 2. Siapkan Environment Produksi (`.env.prod`)

Di dalam `/opt/giras/giras-backend/`, salin template dan sesuaikan seluruh nilai sensitif:

```bash
cp .env.example .env.prod
chmod 600 .env.prod
```

Pastikan variabel penting berikut terisi benar di `.env.prod`:

```env
DJANGO_SECRET_KEY=<generate-minimal-50-karakter-acak>
DJANGO_DEBUG=False
DJANGO_ALLOWED_HOSTS=tryout.domainanda.id,www.tryout.domainanda.id
DJANGO_TIME_ZONE=Asia/Jakarta
APP_VERSION=1.0.0

DB_NAME=giras_db
DB_USER=giras
DB_PASSWORD=<password-mysql-kuat>
MYSQL_ROOT_PASSWORD=<password-root-mysql-kuat>
DB_CONN_MAX_AGE=60

CORS_ALLOWED_ORIGINS=https://tryout.domainanda.id
CSRF_TRUSTED_ORIGINS=https://tryout.domainanda.id
FRONTEND_BASE_URL=https://tryout.domainanda.id

# Email Transaksional (verifikasi email & reset password)
DEFAULT_FROM_EMAIL=no-reply@domainanda.id
EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend
EMAIL_HOST=smtp.resend.com
EMAIL_PORT=587
EMAIL_HOST_USER=resend
EMAIL_HOST_PASSWORD=<api-key-smtp>
EMAIL_USE_TLS=True

# Opsional: AI Question Generator, Observability & Anti-Abuse Throttling
GEMINI_API_KEY=<kunci-google-ai-studio>
GEMINI_MODEL=gemini-3.5-flash-lite
SENTRY_DSN=
SLOW_REQUEST_THRESHOLD_MS=1000
THROTTLE_RATE_LOGIN=20/min
THROTTLE_RATE_REGISTRATION=10/hour
THROTTLE_RATE_PASSWORD_RESET=5/min
THROTTLE_RATE_VOUCHER=15/min
THROTTLE_RATE_AI_GENERATION=10/min

# Payment Provider ('manual' default tanpa akun PG, atau 'midtrans' saat siap live)
PAYMENT_PROVIDER=manual

# Reverse Proxy HTTPS (Cloudflare / Caddy / Nginx host)
SECURE_SSL_REDIRECT=True
USE_X_FORWARDED_PROTO=True
# Tetap False di Docker Compose karena Nginx melayani /media/ langsung dari volume backend_media:ro
DJANGO_SERVE_MEDIA=False

# Runtime Docker Compose
VITE_API_BASE_URL=/api
APP_HTTP_PORT=8080
GUNICORN_WORKERS=3
GUNICORN_THREADS=2
RUN_MIGRATIONS=true
```

> **Tip Generate Secret Key:**
> `python3 -c "import secrets; print(secrets.token_urlsafe(50))"`

---

## 3. Jalankan Stack Produksi

Dari `/opt/giras/giras-backend/`:

```bash
docker compose -f docker-compose.prod.yml --env-file .env.prod up -d --build
```

Cek status kontainer dan kesehatan layanan:

```bash
docker compose -f docker-compose.prod.yml ps
curl -fsS http://127.0.0.1:8080/api/health/
curl -fsS http://127.0.0.1:8080/api/health/ready/
```

Respons `/api/health/ready/` yang sehat:
```json
{
  "status": "ok",
  "database": "ok",
  "db_latency_ms": 1.25,
  "cache": "ok",
  "timezone": "Asia/Jakarta",
  "version": "1.0.0"
}
```

---

## 4. Inisialisasi Akun Admin & Role RBAC

Buat akun superuser pertama dan pastikan grup RBAC terbentuk:

```bash
docker exec -it giras-backend python manage.py createsuperuser
```

*(Opsional khusus staging)* Jika ingin mengisi contoh tryout CPNS/UTBK/SMA:
```bash
docker exec -it giras-backend python manage.py seed_demo
```
> **Peringatan**: Jangan jalankan `seed_demo` di server produksi publik karena akun demo menggunakan password standar.

---

## 5. HTTPS / TLS (Wajib untuk Produksi)

Disarankan memasang reverse proxy HTTPS di depan port `APP_HTTP_PORT` (mis. `127.0.0.1:8080`) menggunakan **Caddy** (SSL Let's Encrypt otomatis):

```caddyfile
tryout.domainanda.id {
    reverse_proxy 127.0.0.1:8080
}
```

Atau gunakan Nginx + Certbot (`certbot --nginx -d tryout.domainanda.id`) dan arahkan `proxy_pass http://127.0.0.1:8080;` dengan header `X-Forwarded-Proto $scheme`.

---

## 6. Media Uploads (`/media/`) & Backup Harian Otomatis

### Penyajian & Backup Media
- Di `docker-compose.prod.yml`, volume `backend_media` di-mount ke container `backend` (`/app/media`, read-write) dan ke container `frontend` Nginx (`/app/media`, **read-only**).
- Nginx melayani `/media/` (avatar WebP, gambar soal WebP, audio listening MP3/OGG/WAV/M4A/WebM dengan dukungan HTTP `Range`, dan lampiran PDF) secara langsung tanpa membebani Gunicorn, dengan batas upload `client_max_body_size 20m` (mendukung audio hingga 15 MB) dan penerusan `X-Forwarded-Proto` agar URL absolut tetap `https://...`.
- Pastikan `backend_media` juga di-backup berkala bersama database MySQL, misalnya:
  ```bash
  docker run --rm -v giras-backend_backend_media:/data:ro -v /opt/giras/backups:/backup alpine \
    tar czf /backup/giras_media_$(date +%Y%m%d).tar.gz -C /data .
  ```

### Backup Database MySQL Harian Otomatis

Script [backup_mysql.sh](../scripts/backup_mysql.sh) sudah mendukung kompresi `gzip` dan retensi otomatis (default 14 hari).

Contoh uji manual:
```bash
set -a && source .env.prod && set +a
DOCKER_CONTAINER=giras-db BACKUP_DIR=/opt/giras/backups ./scripts/backup_mysql.sh
```

Tambahkan ke `crontab -e` agar berjalan otomatis setiap pukul 02.00 WIB:
```cron
0 2 * * * cd /opt/giras/giras-backend && /bin/bash -c 'set -a && source .env.prod && set +a && DOCKER_CONTAINER=giras-db BACKUP_DIR=/opt/giras/backups ./scripts/backup_mysql.sh >> /var/log/giras-backup.log 2>&1'
```

Contoh restore jika dibutuhkan:
```bash
gunzip -c /opt/giras/backups/giras_db_YYYYMMDDTHHMMSSZ.sql.gz | docker exec -i -e MYSQL_PWD="$DB_PASSWORD" giras-db mysql -u "$DB_USER" "$DB_NAME"
```

---

## 7. Audit Keamanan Sebelum Go-Live

Jalankan checklist bawaan Django pada konfigurasi produksi:
```bash
docker exec -it giras-backend python manage.py check --deploy
```
Pastikan tidak ada peringatan `security.W*` yang tersisa (kecuali yang sengaja ditangani di layer proxy/CDN).
