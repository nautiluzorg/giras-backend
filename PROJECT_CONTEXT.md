# GIRAS Backend - Project Context

Catatan konteks terakhir project agar pekerjaan dapat dilanjutkan pada sesi berikutnya.

Tanggal catatan terakhir: 2026-12-06
Branch: `main`
Root project: `/home/androidlinux/PROJECT GIRAS/giras-backend`

## Ringkasan project

GIRAS Backend adalah backend platform online assessment digital berbasis Django 6.1 dan Django REST Framework.

Domain utama:

- `config`: JWT auth, RBAC (4 role), throttling, OpenAPI/Swagger (`drf-spectacular`), pluggable background task runner, production security hardening, structured logging, dan health check (`/api/health/`).
- `questions`: bank soal, metadata, authoring & versioning manual, review manual, audit, dan AI-generated question workflow (Google AI Studio / Gemini).
- `exams`: exam CRUD, blueprint & generator draft revision otomatis, publish revision service, dan immutable assessment snapshot dengan model/admin immutability guard.
- `attempts`: pengerjaan peserta (single choice, multiple choice, essay/non-objective), deadline/expiration, manual grading, objective & partial scoring, dan API analisis statistik CTT (KR-20 & Cronbach's Alpha).

Arsitektur yang dipilih adalah modular monolith Django.

## Struktur project saat ini

```text
.github/workflows/
  ci.yml                GitHub Actions CI (ruff, check, migrations, OpenAPI, tests di MySQL)

config/
  settings.py           Konfigurasi Django, MySQL, CORS, JWT, DRF, Swagger, security & logging via python-dotenv
  urls.py               Routing utama API, OpenAPI/Swagger, auth, health check, dan admin
  auth_views.py         JWT obtain/refresh (throttled) & /api/auth/me/
  permissions.py        RBAC groups (Participant, Author, Reviewer, Admin) & attempt ownership check
  throttles.py          LoginRateThrottle & AIGenerationRateThrottle
  tasks.py              Pluggable async background task dispatcher (sync / thread)
  health_views.py       GET /api/health/ (DB connectivity check)
  asgi.py
  wsgi.py

questions/
  models.py             Bank soal, metadata, versioning (SSoT via QuestionVersion + sync_from_version), review, audit, AI runs
  serializers.py        Snapshot delivery, authoring CRUD, AI generation, dan review workflow
  views.py
  urls.py
  admin.py
  services/
    ai_generation.py    Validasi ketat (boolean, duplikat opsi, TRUE_FALSE), normalisasi, dan import idempotent DRAFT
    authoring.py        Create manual question, edit DRAFT/REVISION_REQUIRED, dan branch versi baru (v2+)
    review.py           State machine review manual, status history, audit log, dan SSoT sync saat publish
    providers/
      prompts.py        System prompt berversi (question-generation-v1)
      google_ai_studio.py Adapter Google Gemini API (sync 201 & async 202) dengan Pydantic structured output
  migrations/
  tests.py

exams/
  models.py             Exam, blueprint, revision, immutable snapshot (+ model immutability guard)
  services.py           publish_assessment_revision, get_active_revision, create_draft_revision_from_blueprint
  serializers.py
  views.py              Exam CRUD, revision list/create (manual/blueprint), dan publish revision
  urls.py
  admin.py
  management/commands/
    setup_roles.py      Management command untuk inisialisasi group RBAC default
  migrations/
  tests.py

attempts/
  models.py             Attempt (+ expires_at & index), AttemptResponse (+ selected_options & manual grading audit), AttemptScore, CTT models
  services.py           Start/expire/save/submit attempt, multi-choice & manual grading, scoring, dan CTT (KR-20 & Cronbach's Alpha)
  serializers.py
  views.py              Alur peserta end-to-end, manual grading, dan API CTT analysis (sync 201 & async 202)
  urls.py
  admin.py
  migrations/
  tests.py

.env                    Konfigurasi lokal (di-ignore git)
.env.example            Template environment variable (terlacak git)
pyproject.toml          Konfigurasi linter ruff
requirements.txt
manage.py
PROJECT_CONTEXT.md
```

## Autentikasi & RBAC

- **Autentikasi**: JWT Bearer Token (`POST /api/auth/token/`, `POST /api/auth/token/refresh/`, `GET /api/auth/me/`).
- **4 Role RBAC** (inisialisasi via `myvenv/bin/python manage.py setup_roles`):
  - `Participant`: melihat exam aktif dan mengerjakan/melihat `Attempt` miliknya sendiri (akses attempt peserta lain → `403 Forbidden`; akses preview `/api/exams/<id>/questions/` → `403 Forbidden`).
  - `Author`: authoring soal manual, edit `DRAFT`/`REVISION_REQUIRED`, branch versi baru, AI generation (throttled), submit review, dan akses baca internal.
  - `Reviewer`: review soal (rubrik skor 1–5), approve/reject, publish/retire soal, manual grading jawaban peserta, dan akses baca internal.
  - `Admin` / `is_superuser`: akses penuh termasuk CRUD exam, buat/publish `AssessmentRevision`, dan memicu `AssessmentAnalysisRun` (CTT).

## Daftar lengkap API saat ini

### Health, Docs & Auth

```text
GET  /api/health/                           (AllowAny - cek konektivitas database)
GET  /api/schema/                           (OpenAPI 3 schema)
GET  /api/docs/                             (Swagger UI)
GET  /api/redoc/                            (ReDoc UI)
POST /api/auth/token/                       (JWT login, throttled)
POST /api/auth/token/refresh/               (JWT refresh, throttled)
GET  /api/auth/me/                          (Profil user + daftar role)
```

### Exams & Revisions

```text
GET  /api/exams/                            (IsAuthenticated - active exams)
POST /api/exams/                            (IsAdminRole)
GET  /api/exams/<id>/                       (IsAuthenticated - active exam)
PATCH/PUT /api/exams/<id>/                  (IsAdminRole)
GET  /api/exams/<exam_id>/revisions/        (IsInternalStaff)
POST /api/exams/<exam_id>/revisions/        (IsAdminRole - draft manual atau dari blueprint_id)
POST /api/exams/revisions/<id>/publish/     (IsAdminRole - freeze snapshot & retire revision lama)
GET  /api/exams/<exam_id>/questions/        (IsInternalStaff - preview snapshot tanpa kunci jawaban)
```

### Questions (Authoring, AI Generation & Review Workflow)

```text
POST /api/questions/                                (IsAuthorOrAdmin - buat soal manual v1 DRAFT)
POST /api/questions/<question_id>/versions/         (IsAuthorOrAdmin - branch versi baru v2+ DRAFT)
GET  /api/questions/versions/                       (IsInternalStaff - list & filter)
GET  /api/questions/versions/<version_id>/          (IsInternalStaff - detail + options/reviews/history)
PATCH/PUT /api/questions/versions/<version_id>/     (IsAuthorOrAdmin - edit khusus DRAFT/REVISION_REQUIRED)
POST /api/questions/versions/<version_id>/submit-review/  (IsAuthorOrAdmin)
POST /api/questions/versions/<version_id>/reviews/        (IsReviewerOrAdmin)
POST /api/questions/versions/<version_id>/publish/        (IsReviewerOrAdmin)
POST /api/questions/versions/<version_id>/retire/         (IsReviewerOrAdmin)
POST /api/questions/ai-generation/                  (IsAuthorOrAdmin, throttled; 201 sync / 202 async)
GET  /api/questions/ai-generation/<run_id>/         (IsInternalStaff - polling hasil & kandidat)
```

### Attempts, Manual Grading & CTT Analysis

```text
POST     /api/attempts/exams/<exam_id>/start/                  (IsParticipantOrAdmin - 409 jika belum published)
GET      /api/attempts/<attempt_id>/                           (Owner / Admin)
GET      /api/attempts/<attempt_id>/questions/                 (Owner / Admin - snapshot + saved_response)
POST/PUT /api/attempts/<attempt_id>/responses/                 (Owner / Admin - single/multi option & text)
POST     /api/attempts/<attempt_id>/submit/                    (Owner / Admin - atomic submit/expire + scoring)
GET      /api/attempts/<attempt_id>/result/                    (Owner / Admin - setelah SUBMITTED/EXPIRED)
POST     /api/attempts/<attempt_id>/responses/<resp_id>/grade/ (IsReviewerOrAdmin - manual grading + rescore)
POST     /api/attempts/revisions/<revision_id>/analysis-runs/  (IsAdminRole - 201 sync / 202 async CTT)
GET      /api/attempts/analysis-runs/<run_id>/                 (IsInternalStaff - laporan CTT)
```

## Status verifikasi terakhir

```text
ruff check .                                  All checks passed (0 errors)
manage.py check                               OK (0 issues)
manage.py makemigrations --check --dry-run    No changes detected
manage.py spectacular --validate              0 errors, 0 warnings
manage.py test --noinput                      32 tests passed (termasuk concurrency TransactionTestCase)
```

Command verifikasi lengkap:

```bash
cd "/home/androidlinux/PROJECT GIRAS/giras-backend"
myvenv/bin/ruff check .
myvenv/bin/python manage.py check
myvenv/bin/python manage.py makemigrations --check --dry-run
myvenv/bin/python manage.py spectacular --validate --file /dev/null
myvenv/bin/python manage.py test --noinput --verbosity=2
```

Menjalankan production WSGI server (contoh):

```bash
myvenv/bin/gunicorn config.wsgi:application --bind 0.0.0.0:8000 --workers 3
```

## Catatan operasional sebelum deploy production

- Rotasi password MySQL lama yang sempat ada di commit awal (`origin/main`) sebelum deploy ke server publik/staging.
- Isi `DJANGO_DEBUG=False`, `DJANGO_SECRET_KEY` kuat, `DJANGO_ALLOWED_HOSTS` domain produksi, dan `GEMINI_API_KEY` di environment server.
- Jalankan `python manage.py migrate` dan `python manage.py setup_roles` pada environment baru.
- Jika volume batch AI/CTT sangat tinggi pada multi-worker production, ganti implementasi di `config/tasks.py` dengan broker task queue eksternal (mis. Celery + Redis) tanpa perlu mengubah kontrak endpoint (`202 Accepted` + polling `GET`).
