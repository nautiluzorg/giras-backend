# GIRAS Backend - Project Context

Catatan konteks terakhir project agar pekerjaan dapat dilanjutkan pada hari berikutnya.

Tanggal catatan terakhir: 2026-11-17
Branch: `main`
Root project: `/home/androidlinux/PROJECT GIRAS/giras-backend`

## Ringkasan project

GIRAS Backend adalah backend platform online assessment digital berbasis Django dan Django REST Framework.

Domain utama:

- `questions`: bank soal, metadata, versi soal, review, audit, dan AI-generated question workflow.
- `exams`: exam, blueprint, aturan pemilihan soal, revision, dan immutable assessment snapshot.
- `attempts`: pengerjaan peserta, response, scoring, dan analisis statistik CTT.

Arsitektur yang dipilih adalah modular monolith Django. Belum diarahkan ke microservices.

## Struktur project saat ini

```text
config/
  settings.py       Konfigurasi Django dan database
  urls.py           Routing utama API dan admin
  asgi.py
  wsgi.py

questions/
  models.py         Bank soal, metadata, versioning, review, audit, AI generation
  serializers.py
  views.py
  urls.py
  admin.py
  services/
    __init__.py
    ai_generation.py
  migrations/
  tests.py

exams/
  models.py         Exam, blueprint, revision, item/option snapshot
  serializers.py
  views.py
  urls.py
  admin.py
  migrations/
  tests.py

attempts/
  models.py         Attempt, response, score, CTT analysis
  serializers.py
  views.py
  urls.py
  services.py       Scoring dan analisis CTT
  admin.py
  migrations/
  tests.py

manage.py
requirements.txt
PROJECT_CONTEXT.md
```

## Alur domain yang direncanakan

```text
AI / author membuat soal
    ↓
Question + QuestionVersion DRAFT
    ↓
Review manual oleh team
    ↓
QuestionVersion APPROVED / PUBLISHED
    ↓
AssessmentRevision
    ↓
AssessmentItemSnapshot + AssessmentOptionSnapshot
    ↓
Attempt peserta
    ↓
AttemptResponse
    ↓
AttemptScore dan laporan analisis
```

Snapshot berarti salinan resmi soal saat revision dipublish. Perubahan pada soal asli tidak boleh mengubah histori peserta. Jika ada perubahan soal untuk ujian berikutnya, buat `AssessmentRevision` baru.

## Fitur yang sudah tersedia

### Questions

- `Question` untuk soal legacy dan soal reusable.
- `QuestionBank` dan `QuestionBankItem`.
- Metadata assessment: category, subject, topic, subtopic, competency, learning objective, cognitive level, knowledge dimension, tag, dan source.
- `QuestionVersion` dengan workflow:
  - `LEGACY_IMPORTED`
  - `DRAFT`
  - `PENDING_REVIEW`
  - `REVISION_REQUIRED`
  - `APPROVED`
  - `PUBLISHED`
  - `RETIRED`
- `QuestionVersionOption`.
- `QuestionReview`, `QuestionStatusHistory`, dan `QuestionAuditLog`.

### Exams

- `Exam`.
- `AssessmentBlueprint`.
- `BlueprintRule`.
- `AssessmentRevision`.
- `AssessmentItemSnapshot`.
- `AssessmentOptionSnapshot`.

### Attempts

- `Attempt` dengan status `IN_PROGRESS`, `SUBMITTED`, dan `EXPIRED`.
- `AttemptResponse`.
- `AttemptScore`.
- `AssessmentAnalysisRun`.
- `ItemStatistic`.
- `DistractorStatistic`.
- `ReliabilityStatistic` dengan metode KR-20.

## AI question workflow yang sudah dibuat

Model baru di `questions/models.py`:

### `AIGenerationRun`

Mencatat satu batch proses AI:

- provider
- model name
- prompt template version
- prompt text
- input context
- request/response payload
- provider request ID
- status
- candidate count
- creator
- timestamp
- error message

Provider awal yang disiapkan: `GOOGLE_AI_STUDIO`.

### `AIGenerationCandidate`

Mencatat satu kandidat soal dari batch AI:

- nomor kandidat
- raw payload
- normalized payload
- validation errors
- status `GENERATED`, `VALIDATED`, `IMPORTED`, atau `REJECTED`
- relasi ke `QuestionVersion` hasil import

Service ada di:

```text
questions/services/ai_generation.py
```

Fungsi utama:

- `normalize_question_payload(payload)`
- `validate_generation_candidate(candidate)`
- `import_candidate_as_draft(candidate, created_by=None)`

Payload internal saat ini mendukung format:

```json
{
  "question_text": "Berapakah hasil 2 + 2?",
  "question_type": "SINGLE_CHOICE",
  "difficulty": "EASY",
  "language": "id",
  "explanation": "Hasil penjumlahan adalah 4.",
  "options": [
    {"option_text": "3", "is_correct": false},
    {"option_text": "4", "is_correct": true}
  ]
}
```

Kandidat yang valid akan dibuat menjadi `Question` baru dan `QuestionVersion` versi 1 dengan status `DRAFT`. Soal belum boleh langsung dipublish.

Operasi import dibuat idempotent: kandidat yang sudah memiliki `question_version` tidak akan membuat soal duplikat.

## Migration dan testing terakhir

Migration baru:

```text
questions.0005_aigenerationrun_aigenerationcandidate
```

Migration tersebut sudah diterapkan ke database development yang dikonfigurasi project.

Status terakhir:

```text
manage.py check       OK
manage.py test        7 tests passed
makemigrations check  No changes detected
```

Command untuk verifikasi ulang:

```bash
myvenv/bin/python manage.py check
myvenv/bin/python manage.py test --noinput
myvenv/bin/python manage.py showmigrations
```

## API yang tersedia saat ini

```text
GET  /api/exams/
GET  /api/exams/<id>/
GET  /api/exams/<exam_id>/questions/
POST /api/attempts/exams/<exam_id>/start/
GET  /api/attempts/<attempt_id>/
```

API AI generation belum dibuat.

## Keputusan yang sudah disepakati

- Login JWT ditunda sampai endpoint inti stabil.
- API tanpa login hanya untuk local development.
- AI hanya menghasilkan kandidat soal berstatus `DRAFT`.
- Semua soal harus direview manual sebelum menjadi `APPROVED` atau `PUBLISHED`.
- Soal peserta harus diambil dari snapshot revision, bukan langsung dari soal legacy.
- Perubahan soal untuk ujian baru harus memakai revision baru.
- Google AI Studio/Gemini harus diakses dari backend, bukan frontend.
- API key harus disimpan di environment variable `GEMINI_API_KEY`, tidak boleh disimpan di repository.
- Provider AI dibuat melalui adapter/service agar database tidak bergantung pada format vendor tertentu.
- AI tidak langsung membuat soal `PUBLISHED`; seluruh hasil AI masuk sebagai `DRAFT`.
- Team menggunakan form aplikasi untuk meminta generate soal, bukan menulis prompt penuh secara manual setiap kali.
- Backend menggunakan system prompt dan prompt template berversi, ditambah input form dinamis.
- Prompt template harus memiliki versi, misalnya `question-generation-v1` dan `question-generation-v2`.
- Output AI harus berupa structured JSON yang mengikuti schema internal aplikasi.
- Field form minimal: subject, topic, jumlah soal, tipe soal, difficulty, bahasa, competency/learning objective, dan optional additional instruction.
- `additional_instruction` boleh disediakan sebagai tambahan terbatas, tetapi system prompt tidak boleh bebas diubah oleh user biasa.
- AI hanya berperan sebagai pembuat draft; team manusia tetap wajib memeriksa dan menyetujui soal.
- Review manual wajib memeriksa materi, kunci jawaban, opsi, difficulty, bahasa, ambiguity, bias, kompetensi, dan referensi.
- Soal tidak berubah menjadi snapshot ketika `QuestionVersion` dipublish.
- `QuestionVersion` tetap disimpan di bank soal dengan status `PUBLISHED`.
- Snapshot dibuat sebagai salinan tambahan ketika `AssessmentRevision` untuk exam dipublish.
- Snapshot bersifat immutable setelah revision published; perubahan harus menggunakan revision baru.
- Soal sumber tetap disimpan untuk review, audit, reuse, dan pembuatan revision lain.

## Kondisi terbaru dan pemahaman workflow

### Workflow generate soal yang dituju

```text
Team mengisi form generate soal
    ↓
Backend membuat AIGenerationRun
    ↓
Backend menggabungkan system prompt + prompt template version + input form
    ↓
Google Gemini API dipanggil dari backend
    ↓
Response structured JSON disimpan di AIGenerationRun
    ↓
Batch dipecah menjadi AIGenerationCandidate
    ↓
Candidate divalidasi
    ↓
Candidate valid diimport menjadi Question + QuestionVersion DRAFT
    ↓
Team melakukan review manual
    ↓
QuestionVersion APPROVED / PUBLISHED
    ↓
Soal dipilih ke AssessmentRevision DRAFT
    ↓
Saat AssessmentRevision dipublish, dibuat AssessmentItemSnapshot dan AssessmentOptionSnapshot
    ↓
Attempt peserta memakai snapshot
```

### Perbedaan publish soal dan publish exam

```text
QuestionVersion DRAFT
    → QuestionVersion APPROVED
    → QuestionVersion PUBLISHED
```

Perubahan status tersebut hanya terjadi di tabel `QuestionVersion`. Data belum menjadi snapshot.

Snapshot dibuat saat exam/revision dipublish:

```text
QuestionVersion PUBLISHED
    → disalin ke AssessmentItemSnapshot
    → opsi disalin ke AssessmentOptionSnapshot
```

Snapshot menyimpan salinan teks soal, opsi, kunci jawaban, bobot, dan urutan. Relasi ke source version tetap dipertahankan untuk audit, tetapi delivery dan scoring harus membaca data snapshot.

Jika source question diubah setelah snapshot dibuat, histori attempt lama tidak boleh berubah. Jika ada koreksi untuk ujian berikutnya, buat `AssessmentRevision` baru.

## Pekerjaan berikutnya yang paling tepat

### 1. Integrasi Google AI Studio/Gemini

Tambahkan dependency resmi:

```text
google-genai
pydantic
```

Kemudian buat provider, misalnya:

```text
questions/services/providers/
  __init__.py
  google_ai_studio.py
```

Provider harus:

1. Membuat `AIGenerationRun` berstatus `PENDING` atau `RUNNING`.
2. Mengirim prompt ke Gemini.
3. Meminta structured JSON output.
4. Menyimpan response mentah ke `response_payload`.
5. Memecah hasil batch menjadi `AIGenerationCandidate`.
6. Menjalankan validasi internal.
7. Mengimpor kandidat valid menjadi `QuestionVersion DRAFT`.
8. Mengubah run menjadi `COMPLETED` atau `FAILED`.

Integrasi provider belum dibuat sampai catatan ini diperbarui. Model dan service internal sudah siap untuk menerima provider tersebut.

### 2. Buat endpoint AI generation

Target awal:

```http
POST /api/questions/ai-generation/
```

Contoh input:

```json
{
  "subject": "Matematika",
  "topic": "Aljabar",
  "quantity": 3,
  "difficulty": "MEDIUM",
  "question_type": "SINGLE_CHOICE",
  "language": "id"
}
```

Endpoint jangan menerima API key dari client.

### 3. Buat workflow review API

Setelah soal menjadi `DRAFT`, perlu endpoint untuk:

- melihat kandidat dan soal hasil import
- mengirim soal ke `PENDING_REVIEW`
- memberikan review
- mengembalikan ke `REVISION_REQUIRED`
- menyetujui soal
- mempublish versi soal

### 4. Buat service publish revision dan snapshot

Saat revision dipublish:

- hanya question version yang approved/published boleh dipakai
- isi soal disalin ke snapshot
- snapshot tidak boleh diedit setelah publish
- revision lama tetap dipertahankan untuk histori

### 5. Lanjutkan API peserta

Urutan berikutnya:

```text
Start Attempt
→ Get Questions dari Snapshot
→ Save Answer
→ Submit Attempt
→ Score
→ Get Result
```

## Hal yang masih perlu diperhatikan

- `questions/views.py` saat ini masih mengambil soal legacy langsung dari `exam.questions`; delivery kandidat harus dipindahkan ke snapshot.
- `StartAttemptAPIView` masih dapat membuat attempt tanpa revision jika tidak ada revision published; sebaiknya dikembalikan sebagai `409 Conflict`.
- `AttemptResponse` saat ini hanya mendukung satu `selected_option`; multiple choice memerlukan desain multi-option response.
- Scoring belum lengkap untuk essay, short answer, numerical, matching, dan manual grading.
- `AssessmentAnalysisRun` memiliki status `FAILED`, tetapi error handling belum lengkap.
- API belum memiliki authentication dan authorization.
- `config/settings.py` masih memiliki konfigurasi development dan credential hardcoded; belum aman untuk production.
- `Exam` list/detail dan beberapa endpoint belum konsisten memfilter `is_active`.
- Test saat ini masih baseline; perlu API integration test, concurrency test, dan load test.
- Worktree `git` masih memiliki banyak perubahan lokal yang belum di-commit. Jangan menghapus atau melakukan reset tanpa pemeriksaan terlebih dahulu.

## Referensi resmi Gemini API

- https://ai.google.dev/gemini-api/docs/get-started?authuser=3&lang=python
- https://ai.google.dev/gemini-api/docs/structured-output?authuser=14&hl=en
- https://ai.google.dev/gemini-api/docs/api-key?authuser=00
- https://ai.google.dev/api/generate-content?hl=en

## Cara melanjutkan pekerjaan

Mulai dari pemeriksaan:

```bash
cd "/home/androidlinux/PROJECT GIRAS/giras-backend"
myvenv/bin/python manage.py check
myvenv/bin/python manage.py test --noinput
```

Setelah itu lanjutkan integrasi provider Google AI Studio ke `AIGenerationRun` dan `AIGenerationCandidate`. Jangan mulai dari JWT dulu; selesaikan dulu alur generate → validate → review → publish.
