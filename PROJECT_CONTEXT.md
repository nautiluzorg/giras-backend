# GIRAS Backend - Project Context

Catatan konteks terakhir project agar pekerjaan dapat dilanjutkan pada sesi berikutnya.

Tanggal catatan terakhir: 2026-12-06
Branch: `main`
Root project: `/home/androidlinux/PROJECT GIRAS/giras-backend`

## Ringkasan project

GIRAS Backend adalah backend platform online assessment digital berbasis Django dan Django REST Framework.

Domain utama:

- `questions`: bank soal, metadata, versi soal, review manual, audit, dan AI-generated question workflow (Google AI Studio / Gemini).
- `exams`: exam, blueprint, aturan pemilihan soal, revision, service publish snapshot, dan immutable assessment snapshot.
- `attempts`: pengerjaan peserta, deadline/expiration, response, objective scoring, dan analisis statistik CTT.

Arsitektur yang dipilih adalah modular monolith Django. Belum diarahkan ke microservices.

## Struktur project saat ini

```text
config/
  settings.py       Konfigurasi Django, MySQL, CORS, dan Gemini via python-dotenv (.env)
  urls.py           Routing utama API dan admin
  asgi.py
  wsgi.py

questions/
  models.py         Bank soal, metadata, versioning, review, audit, AI generation
  serializers.py    Serializer snapshot delivery, AI generation, dan review workflow
  views.py          Endpoint snapshot soal exam, AI generation, dan review workflow
  urls.py
  admin.py
  services/
    __init__.py
    ai_generation.py        Validasi, normalisasi, dan import idempotent kandidat AI ke DRAFT
    review.py               State machine review manual, status history, dan audit log
    providers/
      __init__.py
      prompts.py            System prompt berversi (question-generation-v1) & builder prompt
      google_ai_studio.py   Adapter Google Gemini API dengan Pydantic structured output
  migrations/
  tests.py

exams/
  models.py         Exam, blueprint, revision, immutable item/option snapshot (+ immutability guard)
  services.py       publish_assessment_revision & get_active_revision
  serializers.py
  views.py          Exam list/detail (filter is_active=True) & publish revision
  urls.py
  admin.py
  migrations/
  tests.py

attempts/
  models.py         Attempt (+ expires_at & index), response, score, CTT analysis
  services.py       Start/expire/save/submit attempt, objective scoring, dan CTT analysis
  serializers.py
  views.py          Alur peserta end-to-end berbasis snapshot
  urls.py
  admin.py
  migrations/
  tests.py

.env                Konfigurasi lokal (di-ignore git)
.env.example        Template environment variable (terlacak git)
manage.py
requirements.txt
PROJECT_CONTEXT.md
```

## Alur domain yang sudah berjalan end-to-end

```text
Team mengisi form generate soal (POST /api/questions/ai-generation/)
    ↓
Backend membuat AIGenerationRun (RUNNING) + gabungkan system prompt v1 & input form
    ↓
Google Gemini API dipanggil dari backend (structured JSON via Pydantic)
    ↓
Response disimpan → dipecah ke AIGenerationCandidate → divalidasi
    ↓
Kandidat valid diimport idempotent menjadi Question + QuestionVersion (DRAFT) + audit/history
    ↓
Review manual (submit-review → reviews [COMMENTED/REVISION_REQUIRED/APPROVED/REJECTED] → publish)
    ↓
QuestionVersion PUBLISHED (tetap di bank soal)
    ↓
Publish AssessmentRevision (POST /api/exams/revisions/<id>/publish/)
    ↓
Salinan immutable dibuat di AssessmentItemSnapshot + AssessmentOptionSnapshot
(revision PUBLISHED sebelumnya otomatis menjadi RETIRED)
    ↓
Peserta Start Attempt → Get Snapshot Questions → Save Answers → Submit → Score → Get Result
    ↓
Analisis statistik CTT (ItemStatistic, DistractorStatistic, ReliabilityStatistic KR-20)
```

Snapshot berarti salinan resmi soal saat revision dipublish. Perubahan pada soal asli tidak mengubah histori peserta, dan snapshot pada revision `PUBLISHED`/`RETIRED` diproteksi oleh model guard (`ValidationError`) serta Django Admin.

## Konfigurasi environment

Project menggunakan `python-dotenv` yang memuat file `.env` dari root project di `config/settings.py`:

- `DJANGO_SECRET_KEY` (wajib)
- `DJANGO_DEBUG`
- `DJANGO_ALLOWED_HOSTS`
- `DB_ENGINE`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT`
- `CORS_ALLOWED_ORIGINS`
- `GEMINI_API_KEY` (diisi di `.env` untuk memanggil Gemini API secara live; tidak pernah diterima dari client)
- `GEMINI_MODEL` (default: `gemini-2.5-flash`)

Template aman tersedia di `.env.example`.

## API yang tersedia saat ini

### Exams

```text
GET  /api/exams/
GET  /api/exams/<id>/
POST /api/exams/revisions/<revision_id>/publish/
GET  /api/exams/<exam_id>/questions/          (berbasis snapshot aktif, tanpa kunci jawaban)
```

### Attempts (Alur Peserta)

```text
POST     /api/attempts/exams/<exam_id>/start/       (409 jika belum ada revision published, set expires_at)
GET      /api/attempts/<attempt_id>/                (termasuk expires_at & remaining_seconds)
GET      /api/attempts/<attempt_id>/questions/      (snapshot + saved_response, tanpa kunci jawaban)
POST/PUT /api/attempts/<attempt_id>/responses/      (validasi item, opsi, status, dan deadline)
POST     /api/attempts/<attempt_id>/submit/         (atomic submit/expire + objective scoring)
GET      /api/attempts/<attempt_id>/result/         (hasil & pembahasan setelah SUBMITTED/EXPIRED)
```

### Questions (AI Generation & Review Workflow)

```text
POST /api/questions/ai-generation/
GET  /api/questions/ai-generation/<run_id>/
GET  /api/questions/versions/                       (filter: workflow_status, is_ai_generated, subject_id, topic_id, difficulty, question_type)
GET  /api/questions/versions/<version_id>/
POST /api/questions/versions/<version_id>/submit-review/
POST /api/questions/versions/<version_id>/reviews/
POST /api/questions/versions/<version_id>/publish/
POST /api/questions/versions/<version_id>/retire/
```

## Migration dan testing terakhir

Migration terbaru yang sudah diterapkan ke database development:

- `questions.0005_aigenerationrun_aigenerationcandidate`
- `exams.0004_assessmentitemsnapshot_question_type_snapshot_and_more`
- `attempts.0004_attempt_expires_at_alter_attempt_participant_id_and_more`

Status terakhir:

```text
manage.py check                       OK (0 issues)
manage.py makemigrations --check      No changes detected
manage.py test --noinput              23 tests passed
```

Command verifikasi:

```bash
cd "/home/androidlinux/PROJECT GIRAS/giras-backend"
myvenv/bin/python manage.py check
myvenv/bin/python manage.py makemigrations --check --dry-run
myvenv/bin/python manage.py test --noinput --verbosity=2
```

## Keputusan arsitektur yang tetap dijaga

- AI hanya menghasilkan kandidat soal berstatus `DRAFT`; tidak boleh langsung `PUBLISHED`.
- Semua soal wajib melewati review manual (`DRAFT` → `PENDING_REVIEW` → `APPROVED` → `PUBLISHED`).
- `GEMINI_API_KEY` hanya dibaca dari environment backend; endpoint menolak `api_key` dari client.
- Soal peserta selalu diambil dari immutable snapshot revision, bukan dari `Question` legacy.
- Perubahan soal untuk ujian baru harus dibuat melalui `AssessmentRevision` baru.

## Pekerjaan berikutnya yang direkomendasikan (Tahap 3)

### 1. Authentication (JWT) & Authorization (RBAC)
- Pasang JWT auth dan pembagian role minimal: `Participant`, `Author`, `Reviewer`, `Admin`.
- Batasi endpoint AI generation, review workflow, dan publish revision hanya untuk role internal (`Author`/`Reviewer`/`Admin`).
- Pastikan peserta hanya bisa mengakses `Attempt` miliknya sendiri (dan pertimbangkan migrasi `Attempt.participant_id` ke FK `AUTH_USER_MODEL` jika peserta memakai user table Django).
- Hapus fallback `reviewer_id` dari body request di `ReviewQuestionVersionAPIView` setelah autentikasi aktif.

### 2. Dokumentasi API & Standar DRF
- Tambahkan konfigurasi `REST_FRAMEWORK` (pagination default, throttling untuk AI generation, filter backend).
- Pasang `drf-spectacular` untuk dokumentasi OpenAPI / Swagger guna mempermudah integrasi dengan frontend (`localhost:5173`).

### 3. Penyempurnaan Authoring, Scoring & Skala
- Tambah endpoint CRUD/edit untuk `QuestionVersion` berstatus `DRAFT` / `REVISION_REQUIRED` (serta pembuatan versi baru v2 dari soal `PUBLISHED`).
- Kurangi duplikasi metadata antara `Question` dan `QuestionVersion` dengan mempertegas `QuestionVersion` sebagai *Single Source of Truth*.
- Dukung `MULTIPLE_CHOICE` (multi-option response) serta rubrik / manual grading untuk `SHORT_ANSWER`, `ESSAY`, `NUMERICAL`, dan `MATCHING`.
- Tambah endpoint untuk membuat `AssessmentRevision` DRAFT dari `AssessmentBlueprint` & `BlueprintRule` serta endpoint untuk memicu & melihat hasil `AssessmentAnalysisRun` (CTT).
- Pertimbangkan pemrosesan async (Celery / Huey / Django-Q2) untuk batch AI generation berukuran besar agar tidak terkena timeout HTTP.

## Hal yang masih perlu diperhatikan

- Password MySQL lama sempat masuk ke commit awal (`origin/main`); pastikan password database dirotasi untuk environment bersama/production.
- API saat ini belum memiliki authentication/authorization dan hanya aman untuk local development.
- Test konkurensi (double submit/start paralel) dan load test belum ditambahkan.
