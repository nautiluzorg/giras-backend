# GIRAS Backend - Project Context

Catatan konteks terkini project agar pekerjaan, deployment, dan pengembangan lanjutan dapat langsung dilanjutkan pada sesi berikutnya.

- **Tanggal catatan terakhir**: 2026-12-09
- **Branch**: `main`
- **Root backend**: `/home/androidlinux/PROJECT GIRAS/giras-backend`
- **Sibling frontend**: `/home/androidlinux/PROJECT GIRAS/giras-frontend`
- **Target utama produk**: Platform tryout & asesmen digital Indonesia untuk **CPNS (SKD TWK/TIU/TKP)**, **UTBK-SNBT**, **Sekolah Kedinasan**, dan **Sekolah (SD, SMP, SMA/SMK)**.

---

## Ringkasan Arsitektur (Modular Monolith Django 6.1 + DRF + MySQL 8.0)

- **`config`**: JWT auth (fleksibel username/email), RBAC 4 role (`Participant`, `Author`, `Reviewer`, `Admin`), rate throttling, OpenAPI 3 (`drf-spectacular`), pluggable background tasks, WhiteNoise staticfiles, Redis cache opsional, structured logging, security hardening produksi, serta health & readiness probes (`/api/health/`, `/api/health/ready/`).
- **`accounts`**: Registrasi publik peserta (`ParticipantProfile` — nama lengkap, WhatsApp, target ujian, domisili, instansi), verifikasi email, lupa/reset password, ubah password, edit profil, serta penonaktifan & anonimisasi akun sesuai **UU No. 27 Tahun 2022 (UU PDP)**.
- **`billing`**: Katalog paket tryout dinamis (`TryoutPackage`), sistem `Voucher` (`PERCENT`, `FIXED_IDR`, `FREE_ACCESS` B2B sekolah/bimbel), `Order` + `PaymentWebhookEvent`, **Pluggable Payment Provider** (`ManualTransferProvider` aktif default tanpa akun PG + `MidtransSnapProvider` dengan verifikasi webhook SHA-512 siap colok), Admin CRUD paket, generator batch kode sekolah (1–500 kode unik), dan Executive Business Analytics.
- **`questions`**: Bank soal berversi (`QuestionVersion` SSoT), kategori/mapel/topik/kompetensi, wacana stimulus bersama (`QuestionStimulus`), bobot opsi TKP (1–5), media URL, upload gambar otomatis kompres **WebP** (Pillow), bulk import soal **CSV & Excel (`.xlsx`)** + template CSV, review manual ber-rubrik, audit trail, dan AI Question Generator (Google Gemini).
- **`exams`**: Manajemen ujian, kebijakan waktu/kuota/acak soal & opsi, enrollment akses (`ExamEnrollment`), kebijakan integritas anti-curang (`require_fullscreen`, `disable_copy_paste`, `max_violations`, `auto_submit_on_violation`), blueprint, immutable `AssessmentRevision` + snapshot subtest/stimulus/soal/opsi, leaderboard per ujian, dan command `seed_demo`.
- **`attempts`**: Pengerjaan CAT peserta (single choice, multi-select partial, TKP option-score, short answer & numerical auto-grade, essay manual grading), timer & auto-expire, skor total & skor per subtest + passing grade, riwayat attempt peserta, **proctoring ringan** (`AttemptProctoringEvent`, deteksi sesi ganda & auto-submit pelanggaran), **Export Rekap Nilai CSV** (Excel UTF-8 BOM + subtest dinamis + pelanggaran), dan analisis psikometri **CTT** (KR-20 & Cronbach's Alpha).

---

## Struktur Direktori Utama

```text
.github/workflows/ci.yml        CI GitHub Actions (MySQL 8.0, ruff, check, migrations, OpenAPI, tests)
Dockerfile                      Multi-stage Python 3.12 non-root image + HEALTHCHECK
docker-compose.prod.yml         Stack produksi: MySQL 8.0 + Redis 7 + Backend Gunicorn + Frontend Nginx
gunicorn.conf.py                Konfigurasi Gunicorn produksi (gthread, max_requests + jitter)
docker/entrypoint.sh            Collectstatic, migrasi opsional, jalankan Gunicorn
scripts/backup_mysql.sh         Backup MySQL terkompresi gzip + retensi otomatis (siap cron harian)
scripts/load_test_tryout.py     CLI load-test konkuren (P50/P95/P99 & RPS) untuk uji Tryout Akbar
docs/DEPLOYMENT.md              Panduan deploy VPS Indonesia, HTTPS/Caddy, .env.prod & backup cron

config/                         Settings, URLs, JWT auth/blacklist, RBAC, throttling, pagination, X-Request-ID middleware, cache, health probes
accounts/                       Public auth lifecycle, ParticipantProfile, email verify, reset password, UU PDP
billing/                        TryoutPackage, Voucher, Order, Manual/Midtrans providers, Admin CRUD & Analytics
questions/                      Bank soal, AI generation, review workflow, CSV/XLSX bulk import, WebP media upload
exams/                          Exam CRUD, policies, enrollment, blueprints, immutable snapshots, leaderboard, seed_demo
attempts/                       CAT attempt engine, scoring, CTT analysis, proctoring audit, Excel CSV export
```

---

## Status Paket Launch (Terselesaikan)

1. **Tahap 0–6 & Assessment Fase A–C**: Fondasi RBAC, bank soal berversi, AI generator, immutable snapshot, CTT, subtest TWK/TIU/TKP, bobot opsi 1–5, stimulus bersama, auto-grade numerik/isian, history, dan leaderboard.
2. **Paket Launch #1 (Public Auth & UU PDP)**: Registrasi publik, login username/email, verifikasi email, reset password, profil peserta, dan anonimisasi akun UU PDP.
3. **Paket Launch #2 (Performa & Ketahanan CBT)**: Offline auto-save queue, KaTeX math rendering, kompresi aset WebP, dan `React.lazy` code splitting (frontend).
4. **Paket Launch #3 (Production Ops & DevOps)**: WhiteNoise, MySQL `utf8mb4` + pooling, Redis cache opsional, timezone WIB (`Asia/Jakarta`), `/api/health/ready/`, Dockerfile, `docker-compose.prod.yml`, backup script, dan `docs/DEPLOYMENT.md`.
5. **Paket Launch #4 (Monetisasi Fleksibel Tanpa Akun PG)**: Katalog paket dinamis, voucher diskon & kode akses sekolah 100%, transfer manual/QRIS statis + approval admin, serta adapter & webhook Midtrans SHA-512 siap pakai.
6. **Paket Launch #5 (Operasional Konten & Sekolah)**: Bulk import soal CSV/Excel `.xlsx` + template CSV + dry run, export rekap nilai peserta CSV Excel-ready per ujian & subtest, dan cetak rapor PDF di frontend.
7. **Paket Launch #6 (Integritas Ujian & Anti-Curang CBT)**: Kebijakan fullscreen/copy-paste/max_violations di `Exam`, `AttemptProctoringEvent`, deteksi sesi ganda, auto-submit pelanggaran, audit proctoring staff, dan kolom pelanggaran di CSV.
8. **Paket Launch #7 (Zero-Django-Admin Ops & WebP Upload)**: Upload gambar soal otomatis WebP (`/api/questions/media/upload/`), Admin CRUD paket, generator batch 1–500 kode sekolah, dan Executive Business Analytics API.
9. **Paket Launch #8 (SEO, PWA Android & Skalabilitas Tryout Akbar)**: Caching berversi berbasis Redis/Django cache untuk katalog publik & leaderboard (`config/cache_utils.py`, invalidasi otomatis saat submit/update), CLI load-test `scripts/load_test_tryout.py`, serta SEO/OpenGraph, `robots.txt`, `sitemap.xml`, dan PWA installable (`manifest.webmanifest` + `sw.js`) di frontend.

---

## Ringkasan Endpoint API Utama

### Health, Docs & Auth (`/api/auth/`)
```text
GET  /api/health/                                 Liveness & cek DB
GET  /api/health/ready/                           Readiness (DB latency, cache, timezone, versi)
GET  /api/schema/ | /api/docs/ | /api/redoc/      OpenAPI 3 & Swagger UI
POST /api/auth/register/                          Registrasi publik Participant (default GENERAL, + UU PDP consent)
POST /api/auth/token/ | /api/auth/token/refresh/  JWT login (username atau email)
POST /api/auth/logout/                            Revokasi refresh token (JWT token blacklist)
GET/PATCH /api/auth/me/                           Profil akun & ParticipantProfile
POST /api/auth/verify-email/ | resend-verification/
POST /api/auth/password-reset/ | password-reset/confirm/
POST /api/auth/change-password/ | deactivate-account/
```

### Billing, Paket, Voucher & Admin Analytics (`/api/billing/`)
```text
GET  /api/billing/packages/ | /packages/<slug>/   Katalog paket publik (+ status is_owned)
POST /api/billing/vouchers/validate/ | /redeem/   Cek diskon & klaim kode akses 100%
GET/POST /api/billing/orders/                     Riwayat pesanan & checkout / klaim gratis
POST /api/billing/orders/<inv>/confirm-transfer/  Peserta kirim referensi transfer manual
POST /api/billing/orders/<inv>/approve/ | cancel/ Approval Admin (auto-enroll) & pembatalan
POST /api/billing/webhooks/midtrans/              Webhook Midtrans terverifikasi SHA-512
GET/POST /api/billing/admin/packages/             Admin CRUD paket (+ PATCH /<id>/)
GET/POST /api/billing/admin/vouchers/ | /batch/   Admin voucher & generator batch kode sekolah
GET  /api/billing/admin/analytics/                Executive business & assessment analytics
```

### Bank Soal, Import & Media (`/api/questions/`)
```text
POST /api/questions/                              Buat soal manual (+ media_url)
POST /api/questions/media/upload/                 Upload gambar soal/stimulus (otomatis WebP)
GET  /api/questions/import/template/              Unduh template CSV Excel-ready
POST /api/questions/import/                       Bulk import soal (.csv / .xlsx, dry_run, auto_publish)
GET  /api/questions/metadata/                     Daftar kategori, bank soal & status konfigurasi AI (Staff)
POST /api/questions/ai-generation/                Generate soal AI (Gemini v2: 4/5 opsi, TKP 1-5, KaTeX)
GET  /api/questions/versions/                     Bank soal & review queue (server-side pagination + search)
GET/PATCH /api/questions/versions/<id>/           Review workflow (submit-review, reviews, publish, retire)
```

### Ujian, Attempt, Proctoring, Export & CTT (`/api/exams/`, `/api/attempts/`)
```text
GET/POST /api/exams/ | /exams/<id>/revisions/     Exam CRUD, snapshot revisions & publish
GET  /api/exams/<id>/leaderboard/                 Peringkat ujian
GET  /api/attempts/dashboard-summary/             Ringkasan live dashboard peserta (KPI, tren, diagnostik, paket, rank)
GET  /api/attempts/me/                            Riwayat attempt peserta (server-side pagination + search)
POST /api/attempts/exams/<id>/start/              Mulai sesi ujian
GET  /api/attempts/<id>/questions/ | /result/     Ambil snapshot soal & hasil skor + subtest
PUT  /api/attempts/<id>/responses/ | POST /submit/ Simpan jawaban & submit ujian
POST/GET /api/attempts/<id>/proctoring-events/    Log integritas & auto-submit batas pelanggaran
GET  /api/attempts/exams/<id>/proctoring-summary/ Audit pelanggaran per ujian (Staff)
GET  /api/attempts/exams/<id>/export-csv/         Export rekap nilai Excel CSV (+ subtest & pelanggaran)
POST /api/attempts/revisions/<id>/analysis-runs/  Analisis statistik CTT
```

---

## Perintah Penting (Lokal)

```bash
# Migrasi & seed demo lokal (akun password: password123 + paket & voucher GIRAS50, SEKOLAHGRATIS)
myvenv/bin/python manage.py migrate
myvenv/bin/python manage.py seed_demo

# Verifikasi lengkap (lint, system check, deploy check, OpenAPI, seluruh 59 unit test)
myvenv/bin/ruff check .
myvenv/bin/python manage.py check
myvenv/bin/python manage.py makemigrations --check --dry-run
myvenv/bin/python manage.py spectacular --validate --file /dev/null
myvenv/bin/python manage.py test --noinput

# Uji beban konkuren lokal/staging sebelum Tryout Akbar
myvenv/bin/python scripts/load_test_tryout.py --base-url http://127.0.0.1:8000 --users 50 --requests-per-user 4 --username peserta_demo --password password123

# Jalankan server lokal
myvenv/bin/python manage.py runserver 0.0.0.0:8000
```

## Paket Robust #1 & Penyempurnaan Pasca-Launch (Selesai)
- **AI Question Generator v2 Standar Nasional**: `questions/services/providers/prompts.py` & `google_ai_studio.py` mendukung 4/5 opsi (A–D & A–E), bobot skor TKP CPNS `1–5` (`option_score`), rumus KaTeX (`$...$`), `expected_answer_text`, dan endpoint metadata staff `GET /api/questions/metadata/`.
- **Server-Side Pagination & Search**: `config/pagination.py` diterapkan ke seluruh endpoint tabel (`questions/versions`, `attempts/me`, `proctoring-summary`, `billing/orders`, `billing/admin/packages`, `billing/admin/vouchers`).
- **Live Participant Dashboard API**: `GET /api/attempts/dashboard-summary/` (`attempts/dashboard_service.py`) menghitung KPI asli peserta, tren skor, diagnostik per subtes, jadwal ujian aktif, paket aktif, dan leaderboard terbaru tanpa data dummy.
- **Security Hardening & Observability**:
  - Dedicated anti-abuse throttling (`RegistrationRateThrottle`, `PasswordResetRateThrottle`, `VoucherRateThrottle`).
  - JWT refresh-token revocation via `rest_framework_simplejwt.token_blacklist` + endpoint `POST /api/auth/logout/`.
  - `RequestIDAndTimingMiddleware` (`X-Request-ID` header + log tracing + peringatan slow request `>= 1000ms`).
  - Composite database indexes pada `Attempt(participant_id, -started_at)`, `QuestionVersion(workflow_status, -created_at)`, `QuestionVersion(is_ai_generated, workflow_status)`, dan `Voucher(is_active, -created_at)`.
  - Akun peserta seumur hidup lintas jenjang (default `GENERAL` saat registrasi).

## Status Kesiapan Go-Live
Seluruh **Paket Launch #1 sampai #8** dan **Paket Robust #1** telah selesai dan terverifikasi (**59/59 test lulus**). Sistem siap untuk uji coba end-to-end dan deployment ke server produksi Indonesia (lihat `docs/DEPLOYMENT.md`).
