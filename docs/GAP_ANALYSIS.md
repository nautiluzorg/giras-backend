# GIRAS Backend — Gap Analysis terhadap AGENTS.md & REFERENSI_GIRAS.md

- **Tanggal audit**: 2026-12-09
- **Commit acuan**: `306da2b` (branch `main`)
- **Acuan**: `AGENTS.md` dan `docs/REFERENSI_GIRAS.md` (v1.0, 9 Desember 2026)
- **Ruang lingkup audit**: Seluruh codebase `giras-backend` (5 Django apps + `config` + `scripts` + `docker` + CI) serta pemeriksaan lintas-repo *read-only* terhadap teks UI & pengalaman kandidat di sibling `../giras-frontend` untuk verifikasi kepatuhan Bagian 6 dan Bagian 14.

> **Status Lokasi Dokumen Referensi**:  
> ✅ Sudah diselaraskan: `REFERENSI_GIRAS.md` telah dipindahkan ke `docs/REFERENSI_GIRAS.md` sesuai acuan `AGENTS.md` (baris 4). `AGENTS.md` tidak diubah.

---

## 1. Ringkasan Arsitektur Project Saat Ini

### 1.1 Stack Teknologi
- **Backend**: Modular Monolith **Python 3.12**, **Django 6.1**, **Django REST Framework 3.18.0** (`requirements.txt`).
- **Database**: **MySQL 8.0** (`mysqlclient==2.2.8`, `utf8mb4`, `STRICT_TRANS_TABLES`, `CONN_MAX_AGE=60`, `CONN_HEALTH_CHECKS=True`) (`config/settings.py:118-138`).
- **Auth & API Docs**: JWT (`djangorestframework_simplejwt==5.5.1` + `token_blacklist`), OpenAPI 3 (`drf-spectacular==0.30.0`), CORS (`django-cors-headers==4.9.0`).
- **Cache, Static, Media, AI & Export**: Redis 7 opsional (`redis==8.2.0`, fallback `LocMemCache`), WhiteNoise (`whitenoise==6.12.0`), Pillow 13.0 (auto-WebP), OpenPyXL 3.1.5 (import `.xlsx`), Google GenAI SDK (`google-genai==3.7.0`, model default `gemini-2.5-flash`), optional Sentry SDK.
- **Deployment & CI**: Multi-stage `Dockerfile` non-root, `gunicorn.conf.py`, `docker-compose.prod.yml` (MySQL + Redis + Backend + Frontend Nginx), `scripts/backup_mysql.sh`, `scripts/load_test_tryout.py`, GitHub Actions CI (`.github/workflows/ci.yml`: `ruff`, `check`, `makemigrations --check`, `spectacular --validate`, `manage.py test` — 59 unit test lulus).
- **Sibling Frontend**: `../giras-frontend` (React + Vite + TypeScript + MUI + Zustand + TanStack Query + KaTeX + PWA).

### 1.2 Struktur Folder Backend
```text
giras-backend/
├── config/       # Settings, URLs, JWT auth/throttle, RBAC 4 role, pagination, RequestID middleware, cache_utils, tasks (sync/thread), health probes
├── accounts/     # Public auth lifecycle, ParticipantProfile, email verify, password reset/change, UU PDP account anonymization
├── billing/      # TryoutPackage, Voucher (PERCENT/FIXED_IDR/FREE_ACCESS), Order, PaymentWebhookEvent, Manual & Midtrans providers, Admin CRUD & Analytics
├── questions/    # Master parsial (AssessmentCategory, Subject, Topic, Subtopic, Competency, Objective, Indicator, Cognitive, Knowledge, Source, Tag), QuestionStimulus, QuestionBank, Question & QuestionVersion (SSoT), Review/StatusHistory/AuditLog, AI Generation (Gemini v2), CSV/XLSX import, WebP media upload
├── exams/        # Exam + integrity policies, ExamEnrollment, AssessmentBlueprint + BlueprintRule, AssessmentRevision + immutable snapshots (Stimulus, Section, Item, Option), Leaderboard, management commands (seed_demo, setup_roles)
├── attempts/     # Attempt engine, AttemptResponse, AttemptScore, AttemptSectionScore, AttemptItemOrder, AttemptProctoringEvent, CTT analysis (Run, ItemStatistic, DistractorStatistic, ReliabilityStatistic), Dashboard summary, CSV export
├── scripts/      # backup_mysql.sh, load_test_tryout.py
├── docker/       # entrypoint.sh
└── docs/         # DEPLOYMENT.md (+ GAP_ANALYSIS.md ini)
```

### 1.3 Inventaris Skema Database Saat Ini (38 Model Aplikasi + Auth Django)
- **`accounts` (1 model)**: `ParticipantProfile`.
- **`billing` (4 model)**: `TryoutPackage`, `Voucher`, `Order`, `PaymentWebhookEvent`.
- **`questions` (20 model)**: `AssessmentCategory`, `Subject`, `Topic`, `Subtopic`, `Competency`, `LearningObjective`, `LearningIndicator`, `CognitiveFramework`, `CognitiveLevel`, `KnowledgeDimension`, `QuestionSource`, `Tag`, `QuestionStimulus`, `QuestionBank`, `Question`, `QuestionBankItem`, `QuestionOption`, `QuestionVersion`, `QuestionVersionOption`, `QuestionReview`, `QuestionStatusHistory`, `QuestionAuditLog`, `AIGenerationRun`, `AIGenerationCandidate` *(total 24 model di `questions/models.py`)*.
- **`exams` (9 model)**: `Exam`, `ExamEnrollment`, `AssessmentBlueprint`, `BlueprintRule`, `AssessmentRevision`, `AssessmentStimulusSnapshot`, `AssessmentSectionSnapshot`, `AssessmentItemSnapshot`, `AssessmentOptionSnapshot`.
- **`attempts` (10 model)**: `Attempt`, `AttemptResponse`, `AttemptScore`, `AttemptSectionScore`, `AttemptItemOrder`, `AttemptProctoringEvent`, `AssessmentAnalysisRun`, `ItemStatistic`, `DistractorStatistic`, `ReliabilityStatistic`.
- **Total**: **48 model domain** (+ Django `auth_user`, `auth_group`, `token_blacklist`, dll.).

### 1.4 Modul & Fitur yang Sudah Berjalan Baik
1. **Immutable Snapshot Assessment Architecture**: `QuestionVersion` (SSoT) dibekukan menjadi `AssessmentRevision` + `AssessmentSectionSnapshot` + `AssessmentStimulusSnapshot` + `AssessmentItemSnapshot` + `AssessmentOptionSnapshot` sehingga perubahan soal di masa depan tidak merusak integritas riwayat attempt lama.
2. **Authoring & Review Workflow Bank Soal**: Manual authoring, AI Question Generator v2 (Gemini dengan 4/5 opsi, TKP 1–5, KaTeX), bulk import CSV/XLSX (`dry_run`), upload gambar otomatis WebP, dan review manual ber-rubrik 6 kriteria (`QuestionReview`, `QuestionStatusHistory`, `QuestionAuditLog`).
3. **Engine CAT & Scoring**: Single choice, multi-select (+ partial credit), weighted option score (TKP 1–5), auto-grade `SHORT_ANSWER` & `NUMERICAL` (dengan toleransi desimal), manual grading esai, timer server + auto-expire, pengacakan deterministik soal & opsi (`AttemptItemOrder`), passing grade per subtest, dan proctoring ringan (`AttemptProctoringEvent`, deteksi sesi ganda, auto-submit pelanggaran).
4. **Monetisasi B2C Awal & Operasional**: Katalog paket dinamis, voucher diskon & kode akses sekolah 100%, batch voucher generator (1–500 kode), transfer manual + approval admin, adapter & webhook Midtrans SHA-512, dashboard live peserta, export CSV Excel-ready, dan analisis CTT (KR-20 / Cronbach's Alpha).
5. **Privasi UU PDP & Production Readiness**: Consent timestamp, penonaktifan & anonimisasi mandiri akun, JWT logout blacklist, throttling anti-abuse, Redis cache berversi, `X-Request-ID` tracing, health/readiness probes, Docker Compose, dan CI.

---

## 2. Tabel Perbandingan per Area

Keterangan status:
- ✅ **Sudah sesuai** — Selaras penuh dengan `AGENTS.md` dan `REFERENSI_GIRAS.md`.
- 🟡 **Sebagian** — Fondasi atau sebagian fitur ada, tetapi belum lengkap atau ada ketidaksesuaian struktural.
- ❌ **Belum ada** — Entitas/fitur belum tersedia di codebase.

### 2.1 Taxonomy & Katalog (Referensi Bagian 4)

| Dimensi / Entitas | Status | Kondisi Saat Ini & Bukti | Celah terhadap Referensi |
| --- | :---: | --- | --- |
| **Market Category** (`Education`, `Corporate`, `Government Selection`, `Public & Professional`) | ✅ Sudah sesuai | Model `MarketCategory` (`questions/models.py`, migrasi `0008`), diekspos lewat `GET /api/catalog/taxonomy/` & CRUD admin `/api/catalog/admin/market-categories/`, terhubung ke `EducationLevel`, `AssessmentCategory`, `Exam`, `TryoutPackage` (Task 1.2). | — |
| **Education Level / Audience** (`SD`, `SMP`, `SMA/SMK`, `Mahasiswa`, `Kandidat Kerja`, `Karyawan`, dll.) | ✅ Sudah sesuai *(Backend Taxonomy)* | Model `EducationLevel` (`questions/models.py`, migrasi `0008`), terpisah dari `AssessmentCategory`, diekspos di `/api/catalog/taxonomy/` & `/api/catalog/admin/education-levels/`, terhubung ke `Subject`, `Question`/`QuestionVersion`, `Exam`, `TryoutPackage` (Task 1.2). | Hard-code `ParticipantProfile.TargetAssessment` akan diganti di Task 1.3; filter frontend di sesi terpisah. |
| **Exam Category** (`TKA`, `Ujian Sekolah`, `UTBK-SNBT`, `CPNS`, `PPPK`, `Recruitment`, `TOEFL Preparation`, dll.) | ✅ Sudah sesuai | `AssessmentCategory` (`questions/models.py`) dimurnikan sebagai `ExamCategory` dengan relasi `market_category` & `education_levels`, diekspos di `GET /api/catalog/taxonomy/` & `/api/catalog/admin/exam-categories/`, dan `seed_demo` memisahkan `SD/SMP/SMA` ke `EducationLevel` (Task 1.2). | Frontend tinggal mengonsumsi `/api/catalog/taxonomy/` pada sesi frontend. |
| **Exam Type** (`tryout`, `ujian internal`, `diagnostic test`, `pre-test`, `post-test`, `remedial`, `placement test`) | ✅ Sudah sesuai | Model `ExamType` (`questions/models.py`, migrasi `0008`), terhubung ke `Exam` & `TryoutPackage`, diekspos lewat `/api/catalog/taxonomy/` & `/api/catalog/admin/exam-types/` (Task 1.2). | — |
| **Status / Klasifikasi Paket & Ujian** (`resmi/berdasarkan regulasi`, `simulasi persiapan`, `ujian internal institusi`, `asesmen buatan organisasi`) | ✅ Sudah sesuai | `AssessmentStatus` (4 nilai wajib) + `disclaimer_text` + `get_effective_disclaimer()` tersedia pada `Exam` & `TryoutPackage` (Task 1.1). | — |
| **Subject / Competency** | ✅ Sudah sesuai | `Subject` (`questions/models.py:23-40`), `Competency` (`questions/models.py:91-101`), `LearningObjective`, `LearningIndicator` sudah dipisah sebagai master tabel. | Perlu endpoint API CRUD/list master data (saat ini hanya dikelola lewat Django Admin; `GET /api/questions/metadata/` hanya mengembalikan `categories` dan `question_banks`, belum `subjects`/`topics`/`competencies`). |
| **Topic / Subtopic / Indicator** | ✅ Sudah sesuai | `Topic` (`questions/models.py:43-64`), `Subtopic` (`questions/models.py:67-88`), `LearningIndicator` (`questions/models.py:117-134`) sudah terpisah dengan unique constraint per parent. | Sama seperti di atas: belum ada REST API manajemen master data & belum didukung pada bulk import CSV/XLSX (`questions/import_service.py:22-41`). |
| **Question Bank** | ✅ Sudah sesuai | `QuestionBank` & `QuestionBankItem` (`questions/models.py:254-278, 473-500`) sudah memisahkan bank soal dari `Exam`. | Belum memiliki kepemilikan tenant (`organization`) untuk bank soal bersama vs bank soal institusi (Fase 2). |
| **Exam Package vs Exam vs Exam Session** | 🟡 Sebagian | `TryoutPackage` (`billing/models.py:6-56`) membungkus banyak `Exam` (M2M) untuk komersialisasi; `Exam` (`exams/models.py:6-48`) merangkap definisi paket soal/aturan sekaligus jadwal (`available_from`, `available_until`). Tidak ada entitas `ExamSession` terpisah. | Satu paket ujian yang sama belum bisa dijadwalkan dalam beberapa sesi/gelombang/kelas berbeda (mis. Sesi Pagi, Ujian Susulan, Remedial) tanpa menduplikasi `Exam`. |
| **Attempt / Result** | ✅ Sudah sesuai | `Attempt`, `AttemptResponse`, `AttemptScore`, `AttemptSectionScore` (`attempts/models.py:8-183`) sudah terpisah dengan snapshot revisi. | `Attempt.participant_id` masih integer longgar, bukan ForeignKey, dan belum terhubung ke `ExamSession`. |

---

### 2.2 Skema Database (Perbandingan 22 Entitas Referensi Bagian 5 + Metadata Soal Bagian 5.1)

#### A. Perbandingan 22 Entitas Utama (Bagian 5)

| # | Entitas Referensi | Status | Mapping Tabel / Model Saat Ini | Catatan Gap |
| :-: | --- | :---: | --- | --- |
| 1 | `market_categories` | ✅ Sudah sesuai | `questions.MarketCategory` (`questions/models.py`, migrasi `0008`) | Selesai di Task 1.2 (public + admin CRUD API). |
| 2 | `education_levels` | ✅ Sudah sesuai | `questions.EducationLevel` (`questions/models.py`, migrasi `0008`) | Selesai di Task 1.2; `ParticipantProfile.TargetAssessment` diselaraskan di Task 1.3. |
| 3 | `exam_categories` | ✅ Sudah sesuai | `questions.AssessmentCategory` (`questions/models.py`, migrasi `0008`) | Dimurnikan dengan `market_category` & `education_levels` + API di Task 1.2. |
| 4 | `exam_types` | ✅ Sudah sesuai | `questions.ExamType` (`questions/models.py`, migrasi `0008`) | Selesai di Task 1.2 (public + admin CRUD API). |
| 5 | `subjects` | ✅ Sudah sesuai | `questions.Subject` (`questions/models.py:23`) | Sudah ada; perlu API master & relasi opsional ke `education_level`. |
| 6 | `competencies` | ✅ Sudah sesuai | `questions.Competency` (`questions/models.py:91`) (+ `LearningObjective`, `LearningIndicator`) | Sudah ada & sangat baik (mendukung taksonomi kognitif Bloom/Anderson). |
| 7 | `topics` | ✅ Sudah sesuai | `questions.Topic` & `questions.Subtopic` (`questions/models.py:43, 67`) | Sudah mendukung hierarki 2 level (`Topic` → `Subtopic`). |
| 8 | `questions` | 🟡 Sebagian | `questions.Question` & `questions.QuestionVersion` (`questions/models.py:281, 533`) | Versioning sangat kuat, tetapi belum punya `code` unik, `estimated_time_seconds`, `valid_until`, dan `education_level` (lihat rincian 5.1). |
| 9 | `question_options` | ✅ Sudah sesuai | `questions.QuestionOption` & `questions.QuestionVersionOption` (`questions/models.py:503, 686`) | Mendukung `option_text`, `media_url`, `order`, `is_correct`, `option_score`. |
| 10 | `question_assets` | 🟡 Sebagian | Hanya field string `media_url` di `QuestionStimulus`, `QuestionVersion`, `QuestionVersionOption` + upload WebP (`questions/media_service.py`) | Belum ada tabel `QuestionAsset` tersendiri untuk mengelola multi-lampiran (audio listening, PDF, banyak gambar per soal, metadata hak cipta/ukuran, pembersihan orphan files). |
| 11 | `exam_packages` | 🟡 Sebagian | Terpecah antara `exams.Exam` (durasi, aturan, passing score, revision) & `billing.TryoutPackage` (katalog, harga, bundling M2M ke `Exam`) | Belum ada atribut `assessment_status` (Bagian 2/14), `exam_type`, `education_level`, `market_category`, atau `instructions` terpisah dari `description`. |
| 12 | `exam_package_questions` | ✅ Sudah sesuai | `exams.AssessmentRevision`, `AssessmentSectionSnapshot`, `AssessmentItemSnapshot`, `AssessmentOptionSnapshot` (`exams/models.py:177-484`) | Lebih baik dari tabel relasi biasa karena *immutable snapshot* lengkap per revisi. |
| 13 | `exam_sessions` | ❌ Belum ada | Jadwal menempel langsung di `exams.Exam` (`available_from`, `available_until`) tanpa token/gelombang | Tidak mendukung multi-sesi/batch/kelas, token ujian, atau jadwal ujian susulan untuk paket yang sama. |
| 14 | `exam_attempts` | 🟡 Sebagian | `attempts.Attempt` (`attempts/models.py:8`) | Sudah kuat, tetapi `participant_id` bukan FK (`PositiveBigIntegerField`) dan belum punya FK ke `ExamSession` atau `Organization`. |
| 15 | `exam_answers` | 🟡 Sebagian | `attempts.AttemptResponse` (`attempts/models.py:86`) | Mendukung single/multi-select & text + manual grading, tetapi belum punya flag `is_marked_for_review` (ragu-ragu) dan tidak menyimpan pasangan jawaban `MATCHING`. |
| 16 | `exam_results` | ✅ Sudah sesuai | `attempts.AttemptScore` & `attempts.AttemptSectionScore` (`attempts/models.py:137, 155`) | Menyimpan skor total, skor per section, persentase, passing grade, `scaled_score`, `calculation_version`. |
| 17 | `organizations` | ❌ Belum ada | Hanya teks bebas `ParticipantProfile.institution_name` (`accounts/models.py:29`) | Belum ada entitas tenant B2B (sekolah, bimbel, kursus, perusahaan). |
| 18 | `organization_members` | ❌ Belum ada | — | Belum ada keanggotaan user ke organisasi beserta peran scoped per tenant. |
| 19 | `classes_or_groups` | ❌ Belum ada | — | Belum ada kelas, rombel, cabang, batch bimbel, atau departemen/job requisition. |
| 20 | `participants` | 🟡 Sebagian | `auth_user` + `accounts.ParticipantProfile` (`accounts/models.py:5`) | Sudah ada untuk B2C, namun `target_assessment` masih hard-coded enum dan belum mendukung nomor induk siswa/kandidat (NISN/NIK/Employee ID) per organisasi. |
| 21 | `subscriptions_or_orders` | 🟡 Sebagian | `billing.Order`, `billing.Voucher`, `billing.PaymentWebhookEvent`, `exams.ExamEnrollment` | Mendukung pembelian one-time & voucher akses, tetapi belum ada entitas `Subscription` (langganan berkala B2C/B2B, seat quota, feature entitlement). |
| 22 | `audit_logs` | 🟡 Sebagian | Hanya `questions.QuestionAuditLog` (`questions/models.py:770`) dan `attempts.AttemptProctoringEvent` (`attempts/models.py:219`) | Belum ada `AuditLog` terpusat untuk perubahan nilai (`grade_attempt_response`), tindakan sensitif admin (approve/cancel order, ubah paket/voucher/role/exam), maupun aksi pengajar. |

#### B. Audit Metadata Soal (Referensi Bagian 5.1 & `AGENTS.md` baris 15)

| Metadata Wajib (Bagian 5.1) | Status | Bukti di Codebase (`questions/models.py`) | Celah |
| --- | :---: | --- | --- |
| Kode soal unik | ✅ Sudah sesuai | `Question.code` unik (auto-generate `Q-<hex>` bila kosong, 3-step migration `0010`–`0012`), diekspos sebagai `question_code` di serializer & dicari lewat `?search=` (Task 1.4). | — |
| Versi soal | ✅ Sudah sesuai | `QuestionVersion.version_number` + unique constraint `(question, version_number)` (`questions/models.py`). | Sudah sangat baik. |
| Bahasa, mapel/kompetensi, topik, indikator, jenjang | ✅ Sudah sesuai | `language`, `education_level`, `subject`, `topic`, `subtopic`, `competencies`, `learning_objectives`, `learning_indicators` seluruhnya ada di model, API authoring create/update/branch, dan bulk import (Task 1.2 & 1.4). | API CRUD master untuk `Subject`/`Topic`/`Competency`/`Tag` ditangani di Task 1.9. |
| Tingkat kesulitan & estimasi waktu pengerjaan | ✅ Sudah sesuai | `difficulty` (5 level) dan `estimated_time_seconds` tersedia pada `Question`, `QuestionVersion`, API authoring, dan bulk import (Task 1.4). | — |
| Tipe soal (pilihan tunggal, jamak, B/S, menjodohkan, isian, uraian, numerik, dll.) | 🟡 Sebagian | `Question.QuestionType` sudah mendefinisikan 8 tipe (`SINGLE_CHOICE`, `MULTIPLE_CHOICE`, `TRUE_FALSE`, `SHORT_ANSWER`, `ESSAY`, `NUMERICAL`, `MATCHING`, `PASSAGE_BASED`). | `MATCHING` belum memiliki struktur pasangan & scorer (Fase 3). |
| Kunci jawaban, pembahasan, bobot, aturan penilaian | 🟡 Sebagian | `is_correct`, `option_score` (kini native mendukung `Decimal` di `ai_generation.py`), `expected_answer_text`, `numerical_tolerance`, `explanation` ada di `QuestionVersion`/`QuestionVersionOption`; `weight` & `scoring_rule` ada di `AssessmentItemSnapshot` & `BlueprintRule`. | Default `weight`/`scoring_rule` opsional di level bank soal bila dibutuhkan nanti. |
| Sumber soal, pemilik hak, tanggal dibuat, reviewer, status validasi | ✅ Sudah sesuai | `QuestionSource` dilengkapi `rights_owner` & `license_type` (Task 1.4), terhubung via `source_id` di authoring API & `source_name` di bulk import; `created_at`, `author`, `QuestionReview.reviewer`, `approved_at`, `published_at` lengkap. | — |
| Tag kurikulum/kisi-kisi serta masa berlaku | ✅ Sudah sesuai | `Tag` M2M (`tag_ids` di authoring API) dan `valid_until` pada `Question`/`QuestionVersion` tersedia (Task 1.4). | API CRUD master `Tag` masuk Task 1.9. |
| Status: `draft`, `review`, `approved`, `published`, `archived` | ✅ Sudah sesuai | Nilai enum DB `PENDING_REVIEW`/`RETIRED` dipertahankan (Keputusan #2) dengan read-only alias `canonical_status` (`review`/`archived`) dan filter query `?workflow_status=review|archived` (Task 1.4). | — |

---

### 2.3 Fitur Inti CBT Engine (Referensi Bagian 6)

| Area CBT | Status | Kondisi Saat Ini & Bukti | Celah |
| --- | :---: | --- | --- |
| **Exam Configuration** (durasi, jumlah soal, section, bobot, passing criteria, instruksi, aturan navigasi) | 🟡 Sebagian | `Exam` (`exams/models.py:6-48`) mendukung `duration`, `passing_score`, `show_result_immediately`, `show_explanation`. `AssessmentSectionSnapshot` (`exams/models.py:281-307`) mendukung `duration_minutes`, `passing_score`, `scoring_method`. `AssessmentItemSnapshot` mendukung `weight`. | Belum ada field `instructions` terpisah dari `description`, belum ada konfigurasi aturan navigasi (linear/locked section vs bebas pindah section), dan `section.duration_minutes` belum di-enforce oleh timer server pada `Attempt` (timer baru berlaku global per `Exam`). |
| **Question Delivery** (pengacakan soal/opsi, random pool, section-based delivery, media soal) | 🟡 Sebagian | Pengacakan soal (per section) & opsi deterministik (`attempts/services.py:64-109`, `AttemptItemOrder`), random pool via `AssessmentBlueprint` + `BlueprintRule` (`exams/services.py:397-490`), stimulus bersama & gambar WebP (`media_url`). | Random pool terjadi saat publish `AssessmentRevision` (semua peserta dalam revisi yang sama dapat kumpulan soal yang sama, hanya urutannya diacak), belum mendukung random pool per-attempt; belum ada dukungan audio player / media audio listening di backend `QuestionAsset`. |
| **Access Control** (token, jadwal, batas percobaan, eligibility, role/permission) | 🟡 Sebagian | Jadwal `available_from`/`available_until`, `max_attempts`, `is_free` + `ExamEnrollment` (`attempts/services.py:121-147`), RBAC 4 role (`config/permissions.py`). | **Token ujian belum ada** (`exam_token` / rotasi token pengawas); belum ada eligibility berbasis kelas/organisasi/batch. |
| **Candidate Experience** (petunjuk, navigasi soal, penanda ragu-ragu, autosave, resume) | 🟡 Sebagian | Navigasi soal, filter palette, KaTeX, offline auto-save queue (`../giras-frontend/src/domains/assessment/attempt/utils/offlineResponseQueue.ts`), resume attempt `IN_PROGRESS` (`DashboardPage.tsx`, `AttemptQuestionListAPIView`), dan timer server (`AttemptSerializer.remaining_seconds`). | **Penanda ragu-ragu (`markedForReview`) hanya disimpan di Zustand memory frontend** (`attemptStore.ts:27`), tidak disimpan ke `AttemptResponse` backend sehingga hilang saat refresh/pindah perangkat; belum ada halaman/modal instruksi ujian khusus sebelum start; `start_attempt` selalu membuat attempt baru tanpa opsi resume otomatis jika sudah ada attempt `IN_PROGRESS` (perlu dijaga agar peserta tidak tak sengaja membuka 2 attempt bersamaan). |
| **Monitoring** (status peserta, waktu tersisa, progres, koneksi, aktivitas sesi) | 🟡 Sebagian | `GET /api/attempts/exams/<id>/proctoring-summary/` (`attempts/proctoring_service.py:114-150`) menampilkan status attempt, jumlah pelanggaran, breakdown event, dan `last_event_at` (limit 200). | Belum ada dashboard monitoring *live* pengawas real-time (progres jumlah soal terjawab, sisa waktu aktif per peserta, status online/heartbeat koneksi, dan aksi pengawas seperti paksa selesai / tambah waktu). |
| **Scoring** (otomatis, manual, partial credit, negative marking) | 🟡 Sebagian | Otomatis (`SINGLE_CHOICE`, `TRUE_FALSE`, `SHORT_ANSWER`, `NUMERICAL`, `OPTION_SCORE` TKP 1–5), `MULTI_SELECT_PARTIAL` (`attempts/services.py:439-446`), dan manual grading (`grade_attempt_response`, `attempts/services.py:304-349`). | **`PENALTY` / negative marking sudah ada di enum `AssessmentSectionSnapshot.ScoringMethod.PENALTY` (`exams/models.py:285`), tetapi TIDAK diimplementasikan sama sekali di `score_attempt` (`attempts/services.py:385-549`)** — jawaban salah selalu mendapat `0`. Selain itu `MATCHING` belum ada scorer-nya, dan `scaled_score` (`AttemptScore.scaled_score`) belum pernah dihitung/diisi. |
| **Integrity Controls** (audit trail, batas akses, deteksi anomali proporsional) | ✅ Sudah sesuai | `require_fullscreen`, `disable_copy_paste`, `max_violations`, `auto_submit_on_violation`, `AttemptProctoringEvent`, deteksi sesi ganda (`MULTIPLE_SESSION`), IP & User-Agent log (`attempts/proctoring_service.py`). | Cukup proporsional; tinggal pastikan copywriting tidak mengklaim "anti-cheat 100%" dan tambahkan heartbeat / deteksi anomali kecepatan jawab jika diperlukan di tahap lanjut. |
| **Reporting** (skor, analisis per topik, distribusi nilai, ranking, ekspor, laporan institusi) | 🟡 Sebagian | Rapor skor + per section (`AttemptResultAPIView`), live dashboard peserta dengan diagnostik per section (`attempts/dashboard_service.py`), leaderboard (`ExamLeaderboardAPIView`), export CSV Excel-ready (`attempts/export_service.py`), dan analisis CTT (`calculate_ctt_analysis`). | **Belum ada analisis skor per topik/kompetensi/mata pelajaran** di rapor peserta (baru per `section`), belum ada distribusi nilai (histogram/kuartil) per ujian, dan belum ada laporan agregat per kelas/institusi. |
| **Accessibility** (responsif, navigasi keyboard, kontras, dukungan perangkat, desain inklusif) | 🟡 Sebagian | UI responsif + PWA (`giras-frontend`), pengaturan ukuran huruf `A- / A / A+` (`ExamAttemptPage.tsx:737`), tombol bantuan audio (`ExamAttemptPage.tsx:753-759`). | Belum ada shortcut navigasi keyboard penuh saat ujian (`ArrowLeft`/`ArrowRight`, `1-5`/`A-E`, `R` ragu-ragu), audit kontras WCAG belum terdokumentasi, dan dukungan screen-reader/ARIA live regions untuk timer & status autosave masih minim. |
| **Operations** (backup, pemulihan sesi, log, pemantauan performa, dukungan saat ujian) | 🟡 Sebagian | `scripts/backup_mysql.sh`, `RequestIDAndTimingMiddleware` (slow request log >=1000ms), Sentry opsional, `/api/health/` & `/api/health/ready/`, `scripts/load_test_tryout.py`, `docs/DEPLOYMENT.md`. | Belum ada skrip/uji restore otomatis, belum ada SOP & tool dukungan saat ujian (mis. reset sesi terkunci / perpanjang waktu attempt saat gangguan koneksi), dan belum ada export metrics Prometheus/APM. |

---

### 2.4 Fitur Berdasarkan Jenis Pelanggan (Referensi Bagian 7)

| Tipe Pelanggan | Status | Kondisi Saat Ini & Bukti | Celah |
| --- | :---: | --- | --- |
| **Individu / B2C** | 🟡 Sebagian | Registrasi, katalog paket, checkout manual/Midtrans, voucher/kode akses, pengerjaan CAT, riwayat, pembahasan, dashboard progres & leaderboard (`accounts/`, `billing/`, `attempts/`). | Belum ada *preview* contoh soal sebelum beli, belum ada analisis penguasaan per topik/rekomendasi belajar berbasis topik lemah, dan belum ada paket langganan bulanan/periodik. |
| **Sekolah** | ❌ Belum ada | Hanya workaround kode akses batch (`billing/admin_services.py:23-69`) dan kolom teks bebas `institution_name` di profil/CSV export. | Belum ada manajemen sekolah, tahun ajaran, kelas/rombel, guru, siswa, bank soal khusus sekolah, jadwal/token ujian, pengawas, maupun rekap nilai per kelas & mapel. |
| **Bimbel** | ❌ Belum ada | Sama seperti sekolah: baru ada kode akses voucher batch & leaderboard global per ujian. | Belum ada manajemen cabang, kelas/batch, tutor, ranking internal cabang/batch (dengan consent), grafik progres per siswa untuk tutor, atau laporan performa kelas/tutor. |
| **Lembaga Kursus** | ❌ Belum ada | Tidak ada entitas kursus, modul, pre-test/post-test tracking, level peserta, maupun generator sertifikat internal (non-resmi). | Seluruh domain kursus/pelatihan belum ada (target Fase 3). |
| **Perusahaan (Corporate / HRD)** | ❌ Belum ada | Tidak ada entitas perusahaan, lowongan/jabatan (`job_role`/`requisition`), kandidat, tahapan seleksi bertingkat, invitation link akses terbatas, atau laporan HR per posisi. | Seluruh domain korporasi belum ada (target Fase 3). |
| **Admin Platform** | 🟡 Sebagian | Admin CRUD paket & voucher, batch voucher generator, order approval, bank soal/review/AI, exam & revision publish, proctoring summary, CTT, executive analytics (`billing/views.py`, `questions/views.py`, `exams/views.py`, `attempts/views.py`). | Belum ada manajemen tenant/organisasi, manajemen master katalog (CRUD kategori/jenjang/mapel/topik via API), manajemen user & role via API, audit log viewer, dan tiket/support center. |

---

### 2.5 Multi-Tenant & RBAC

| Aspek | Status | Kondisi Saat Ini & Bukti | Celah |
| --- | :---: | --- | --- |
| **Entitas `organizations` & `organization_members`** | ❌ Belum ada | Tidak ada model `Organization` / `OrganizationMember` di seluruh codebase. | Seluruh data (`Exam`, `QuestionBank`, `Question`, `Attempt`, `Order`, `Voucher`) masih bersifat global (*single-tenant*). |
| **Role-Based Access Control (RBAC)** | 🟡 Sebagian | 4 role global berbasis `django.contrib.auth.models.Group`: `Participant`, `Author`, `Reviewer`, `Admin` (`config/permissions.py:4-14`). | Belum mendukung peran institusional/scoped per tenant sebagaimana Referensi Bagian 2.E & 5 (`super_admin`, `org_admin`/admin sekolah, `principal`/kepala sekolah, `teacher`/guru/tutor/HR, `proctor`/pengawas, `participant`). |
| **Isolasi Data Antar Tenant** | ❌ Belum ada | Endpoint staff (`IsInternalStaff`, `IsAdminRole`, `IsAuthorOrAdmin`, `IsReviewerOrAdmin`) dapat mengakses **seluruh** soal, ujian, proctoring summary, export CSV, dan order di sistem tanpa filter `organization_id` (`questions/views.py`, `exams/views.py`, `attempts/views.py`, `billing/views.py`). | Risiko kebocoran data lintas institusi jika fitur B2B dibuka tanpa tenant scoping middleware/queryset filter & object-level permissions. |

---

### 2.6 Monetisasi (Referensi Bagian 8)

| Aspek Monetisasi | Status | Kondisi Saat Ini & Bukti | Celah |
| --- | :---: | --- | --- |
| **B2C One-Time, Bundle & Gratis** | ✅ Sudah sesuai | `TryoutPackage` mendukung `price_idr=0` (gratis), harga satuan/bundel (`exams` M2M), `original_price_idr`, `duration_days`, `Voucher` (`PERCENT`, `FIXED_IDR`, `FREE_ACCESS`), `Order`, `ManualTransferProvider` & `MidtransSnapProvider` (`billing/models.py`, `billing/services.py`, `billing/providers.py`). | Sudah solid untuk validasi pasar Fase 1. |
| **B2C Langganan Berkala (Monthly/Periodic Subscription)** | ❌ Belum ada | Tidak ada model `Subscription` / `SubscriptionPlan` maupun siklus perpanjangan otomatis/manual (`billing/models.py`). | Baru mendukung akses berbasis durasi sekali beli (`duration_days` pada `ExamEnrollment`). |
| **B2B Langganan Institusi (Seat/Kuota/Lisensi Tahunan)** | ❌ Belum ada | Belum ada paket B2B berbasis kuota peserta aktif, jumlah admin, jumlah ujian, kapasitas penyimpanan, atau lisensi tahunan per `Organization`. | Hanya ada generator batch voucher `FREE_ACCESS` yang masih harus diredeem manual satu per satu oleh peserta. |
| **Entitlement & Hak Akses** | 🟡 Sebagian | `grant_package_access` (`billing/services.py:80-104`) membuat `ExamEnrollment` per exam; `start_attempt` (`attempts/services.py:127-136`) memverifikasi enrollment aktif & `expires_at`. | **Bug/celah**: `TryoutPackageSerializer.get_is_owned` (`billing/serializers.py:51-70`) tidak memeriksa `expires_at` sehingga paket kedaluwarsa tetap tampil `is_owned=True`; belum ada entitlement berbasis fitur (mis. akses pembahasan/analitik premium vs standar) atau berbasis organisasi; belum ada alur `REFUNDED` pada `Order.Status` (`billing/models.py:128-133`). |

---

### 2.7 Kualitas Bank Soal (Referensi Bagian 10)

| Standar Kualitas (Bagian 10) | Status | Kondisi Saat Ini & Bukti | Celah |
| --- | :---: | --- | --- |
| **Indikator & tujuan pengukuran jelas** | 🟡 Sebagian | Model `LearningObjective` & `LearningIndicator` ada (`questions/models.py:104-134`), tetapi opsional dan tidak terekspos di API manual authoring/update (`questions/serializers.py:281-336`). | Perlu diekspos di API authoring/review & dapat diwajibkan per kebijakan review. |
| **Workflow review ber-rubrik & verifikasi kunci/pembahasan** | ✅ Sudah sesuai | `QuestionReview` menyimpan 6 skor rubrik (1–5: akurasi konten, akurasi kunci, relevansi akademik, kejelasan bahasa, ambiguitas, kesesuaian kesulitan) + `reference_verified` + transisi `DRAFT → PENDING_REVIEW → APPROVED → PUBLISHED` (`questions/services/review.py`). | Sangat kuat. |
| **Blueprint / kisi-kisi bertanggal versi** | 🟡 Sebagian | `AssessmentBlueprint` & `BlueprintRule` (`exams/models.py:93-174`) tersedia dengan `created_at`/`updated_at`. | Belum ada field `version_label` / `blueprint_date` / `regulation_reference`, belum mendukung definisi section per blueprint rule, dan belum ada REST API CRUD untuk `AssessmentBlueprint` (saat ini hanya bisa dibuat lewat Django Admin!). |
| **Hak cipta & sumber soal sah** | 🟡 Sebagian | `QuestionSource` (`questions/models.py:187-210`) mencatat `source_type`, `name`, `citation`, `url`. | Belum ada field `copyright_owner` / `license_status` dan belum terintegrasi di API authoring & bulk import. |
| **Analisis psikometri (kesukaran, daya pembeda, efektivitas distraktor)** | 🟡 Sebagian | `calculate_ctt_analysis` (`attempts/services.py:551-787`) menghitung `facility_index` (kesukaran), `point_biserial`, `selection_rate` distraktor, serta reliabilitas **KR-20** & **Cronbach's Alpha**. | Field `ItemStatistic.discrimination_index` (upper-lower 27%), `ItemStatistic.item_total_correlation`, dan `DistractorStatistic.is_effective` ada di model (`attempts/models.py:317, 319, 344`), tetapi **belum pernah dihitung** (`is_effective` selalu diisi `None`, 2 kolom lainnya selalu `NULL`). |
| **Pelaporan soal bermasalah & penarikan dari paket aktif** | ❌ Belum ada | Tidak ada model/endpoint `QuestionIssueReport` bagi peserta/pengajar untuk melaporkan soal error/ambigu; `retire_question_version` hanya menghentikan pemilihan di revisi baru, tidak memberi peringatan/mekanisme penarikan cepat pada revisi aktif. | Wajib disediakan sesuai Bagian 10 (baris 564) dan KPI Bagian 13 (`laporan soal bermasalah`). |
| **Riwayat perubahan & tafsir hasil ujian lama** | ✅ Sudah sesuai | `QuestionVersion` + `QuestionStatusHistory` + `QuestionAuditLog` + immutable `AssessmentItemSnapshot` menjaga hasil ujian lama tetap konsisten. | Perlu perbaikan bug cloning/update pada `questions/services/authoring.py` (lihat Bagian 4) dan pencatatan audit log pada bulk import (`questions/import_service.py`). |

---

### 2.8 Tata Kelola, Privasi, Keamanan (Bagian 11) & Integrasi/Skalabilitas Teknis (Bagian 12)

| Aspek | Status | Kondisi Saat Ini & Bukti | Celah |
| --- | :---: | --- | --- |
| **Privasi Data & UU PDP (Bagian 11)** | ✅ Sudah sesuai | Consent tercatat (`privacy_consent_accepted_at`, `privacy_policy_version`), data minimal, anonimisasi & penonaktifan mandiri (`accounts/services.py:213-242`), halaman kebijakan privasi (`../giras-frontend/src/app/pages/PrivacyPolicyPage.tsx`), `send_default_pii=False` di Sentry (`config/settings.py:365`). | Belum ada kebijakan/job otomatis retensi data (mis. auto-purge log proctoring/webhook lama atau akun tidak aktif) dan belum ada export data pribadi peserta (hak portabilitas UU PDP). |
| **Keamanan Transport, Secret, Auth & Throttling** | ✅ Sudah sesuai | Env wajib tanpa fallback secret key (`config/settings.py:27-33, 52`), HSTS/SSL redirect/secure cookies saat `DEBUG=False`, `X_FRAME_OPTIONS='DENY'`, JWT token blacklist (`POST /api/auth/logout/`), dedicated throttles (`config/throttles.py`), formula-injection sanitization di CSV export (`attempts/export_service.py:18-25`), verifikasi SHA-512 Midtrans. | Perlu audit `extract_client_ip` (`attempts/proctoring_service.py:18-25`) agar hanya mempercayai `X-Forwarded-For` di balik reverse proxy tepercaya; endpoint `ExamDetailAPIView`/`ExamListAPIView` tidak meng-cache dan belum ada rate throttle pada endpoint `start_attempt`/`proctoring-events`. |
| **Audit Log Menyeluruh (`AGENTS.md` & Bagian 11)** | 🟡 Sebagian | Baru ada `QuestionAuditLog` (soal) dan `AttemptProctoringEvent` (peserta). | **Tidak ada `AuditLog` untuk perubahan nilai (`grade_attempt_response`), perubahan `Exam`/kebijakan ujian, approval/pembatalan `Order`, CRUD `TryoutPackage`/`Voucher`, atau perubahan role user.** |
| **API Konsisten & Dokumentasi (Bagian 12)** | 🟡 Sebagian | OpenAPI 3 (`drf-spectacular`) tervalidasi di CI, server-side pagination di sebagian besar endpoint tabel. | Beberapa endpoint masih menggunakan `responses={200: dict}` tanpa skema kuat (`attempts/views.py:82, 302, 332, 420`), `ExamListAPIView` dan `PackageListAPIView` belum dipaginasi, serta endpoint `questions/urls.py` di-mount di `/api/` sementara lainnya di `/api/<app>/`. |
| **Background Jobs (Bagian 12)** | 🟡 Sebagian | `config/tasks.py` menyediakan seam `dispatch_background_task` dengan mode `sync` dan `thread` (`threading.Thread(daemon=True)`), dipakai oleh AI generation & CTT analysis. | In-process daemon thread rentan hilang saat Gunicorn worker restart (`max_requests=1000` di `gunicorn.conf.py`), tidak ada retry/dead-letter, dan `export_service.py` (export CSV) serta email verifikasi/reset password (`accounts/services.py:54, 166`) masih berjalan sinkron di HTTP request. |
| **Autosave, Cache, Observability, Load Test & Backup (Bagian 12)** | 🟡 Sebagian | Offline autosave queue + server upsert (`save_attempt_response`), Redis versioned cache (`config/cache_utils.py`), `RequestIDAndTimingMiddleware`, Sentry opsional, `scripts/load_test_tryout.py`, `scripts/backup_mysql.sh`. | Belum ada skrip uji restore backup berkala, belum ada metrik/dashboard observability (Prometheus/OTel), dan `backup_mysql.sh` belum mem-backup volume media upload (`/app/media`). |

---

### 2.9 Kepatuhan Label & Klaim (Referensi Bagian 14 & `AGENTS.md`)

| Aturan Bagian 14 | Status | Temuan Konkret di Codebase (Backend & Sibling Frontend) | Tindakan yang Diperlukan |
| --- | :---: | --- | --- |
| **Larangan klaim ujian/rapor/sertifikat resmi & jaminan lulus** | 🟡 **Backend bersih; Frontend menunggu sesi terpisah** | 1. **`../giras-frontend/src/domains/assessment/attempt/pages/AttemptResultPage.tsx:119`**: `"RAPOR RESMI & SERTIFIKAT HASIL TRYOUT DIGITAL"` *(menunggu sesi frontend)*<br>2. **`../giras-frontend/src/domains/assessment/attempt/pages/AttemptResultPage.tsx:151`**: `"Ringkasan skor akhir, status ambang batas per subtest, dan pembahasan resmi."` *(menunggu sesi frontend)*<br>3. **`../giras-frontend/src/app/pages/ProfilePage.tsx:320`**: `"...sertifikat hasil, dan analitik wilayah."` *(menunggu sesi frontend)*<br>4. **`../giras-frontend/src/app/pages/VerifyEmailPage.tsx:72`**: `"...notifikasi jadwal resmi."` *(menunggu sesi frontend)*<br>5. ✅ **Backend `exams/management/commands/seed_demo.py`**: teks `"Simulasi CAT BKN"` sudah dibersihkan menjadi simulasi persiapan independen + `disclaimer_text` (Task 1.1). | Sisi backend sudah bersih; sisa 4 teks di `../giras-frontend` akan diperbaiki pada sesi frontend terpisah. |
| **Atribut status wajib di setiap paket (`resmi/regulasi`, `simulasi persiapan`, `ujian internal`, `asesmen organisasi`)** | ✅ Sudah sesuai *(Backend)* | `AssessmentStatus` (4 nilai wajib) + `disclaimer_text` + `get_effective_disclaimer()` sudah ditambahkan ke `Exam` (`exams/models.py`, migrasi `0007`) dan `TryoutPackage` (`billing/models.py`, migrasi `0003`), serta diekspos di serializer & Django Admin (Task 1.1). | Frontend tinggal menampilkan badge `assessment_status_label` & `effective_disclaimer` pada sesi frontend nanti. |
| **Label `preparation/prediksi` untuk TOEFL/TOEIC/IELTS/JLPT/TOPIK/HSK & sertifikasi** | ✅ Aman saat ini | Belum ada konten/paket tes bahasa internasional atau sertifikasi profesional di seed/UI saat ini. | Wajib ditegakkan via atribut klasifikasi paket sebelum Fase 4. |
| **Larangan klaim skor IQ klinis & disclaimer non-diagnostik tes psikologi/kepribadian** | 🟡 Perlu perbaikan | Tidak ada klaim skor IQ klinis. Namun **`../giras-frontend/src/app/pages/LandingPage.tsx:85`** mencantumkan kartu `title: 'PSIKOTES', subtitle: 'Kecermatan & EQ'` tanpa label latihan/non-diagnostik. | Ganti/lengkapi label menjadi `"LATIHAN PSIKOTES"` / `"Latihan Penalaran & EQ (Non-Diagnostik)"`. |
| **SNBP bukan ujian CBT** | ✅ Aman saat ini | Tidak ditemukan paket/teks yang menyebut SNBP sebagai simulasi CBT di backend maupun frontend. | Pertahankan; pastikan katalog masa depan memisahkan pemetaan SNBP dari CBT. |
| **TKA, Ujian Sekolah, dan AKM tidak dipertukarkan** | 🟡 Perlu perhatian | **`questions/services/providers/prompts.py:37`** menggabungkan `'SEKOLAH_SMA': 'Standar SMA/SMK/MA (Kurikulum Merdeka / TKA & Persiapan PTN)...'` dan baris 33 menggabungkan SMP dengan Asesmen Nasional. Tidak ada pemisahan entitas antara TKA, Ujian Sekolah, STS/SAS, dan AKM. | Pisahkan kategori/prompt TKA, Ujian Sekolah, STS/SAS, dan AKM sebagai entitas katalog terpisah di database. |
| **Tes fisik, kesehatan, wawancara, praktik tidak digantikan CBT** | ✅ Aman saat ini | Tidak ada klaim penggantian tes fisik/kesehatan/wawancara/praktik dengan CBT. | Pertahankan saat menambah katalog Kedinasan/TNI/POLRI/PPPK. |
| **Label "Lulus / Belum Lulus" pada simulasi** | 🟡 Perlu kehati-hatian | `attempts/export_service.py:117-119` (`LULUS` / `BELUM LULUS`), `AttemptResultPage.tsx:181,190` (`LULUS PASSING GRADE`), `ExamDetailPage.tsx:272`, `DashboardPage.tsx:831` (`peluang kelulusan`). | Pastikan label di UI & CSV memperjelas bahwa itu **memenuhi/belum memenuhi ambang batas simulasi**, bukan jaminan kelulusan seleksi resmi. |

---

## 3. Daftar Hard-Coded yang Seharusnya Dinamis

Aturan `AGENTS.md` (baris 13) & Referensi Bagian 2.C / Bagian 14 melarang hard-code daftar mata pelajaran, jenjang, kategori ujian, atau istilah STS/SAS/TKA. Berikut seluruh temuan hard-code yang perlu dimigrasikan ke master data database:

### 3.1 Backend (`giras-backend`)

| Lokasi File & Baris | Bentuk Hard-Code | Masalah |
| --- | --- | --- |
| `accounts/models.py` *(✅ Selesai — Task 1.3)* | `ParticipantProfile.target_assessment` kini fleksibel (`max_length=50`, default `GENERAL`, tanpa penguncian `choices` keras) dan dilengkapi FK opsional `education_level` & `target_exam_category` (`accounts/migrations/0002`). | Selesai untuk backend; frontend `ProfilePage` akan mengonsumsi master taxonomy pada sesi frontend. |
| `questions/services/providers/prompts.py` *(✅ Selesai — Task 1.3)* | Dipindahkan ke model DB configurable `ExamPromptProfile` (`questions/migrations/0009`) + Admin CRUD `/api/catalog/admin/prompt-profiles/` + `GET /api/questions/metadata/`; `resolve_exam_profile_guideline()` membaca DB lebih dulu dengan fallback aman. | Selesai; profil baru (PPPK, TKA, Corporate, dll.) dapat ditambah tanpa deploy kode. |
| `questions/services/providers/prompts.py` *(✅ Selesai — Task 1.3)* | `SYSTEM_PROMPTS['question-generation-v2']` sudah diperumum untuk seluruh segmen asesmen digital (pendidikan, seleksi publik, pelatihan, organisasi). | Selesai. |
| `exams/management/commands/seed_demo.py` *(✅ Selesai — Task 1.2 & 1.3)* | `DEMO_CATEGORIES`, `DEMO_EDUCATION_LEVELS`, `DEMO_EXAM_TYPES`, `DEMO_MARKET_CATEGORIES`, dan `DEMO_PROMPT_PROFILES` sudah dipisahkan secara bersih (TKA terpisah dari Ujian Sekolah, SD/SMP/SMA terpisah di `EducationLevel`). | Selesai. |
| `questions/import_service.py:238` | Pesan error hard-code `Pilihan: EASY, MEDIUM, HARD.` padahal `Question.Difficulty` punya 5 level (`VERY_EASY`..`VERY_HARD`) | Inkonsistensi validasi/pesan error terhadap enum model. |
| `questions/import_service.py:108` | `OPTION_LETTERS = ('A', 'B', 'C', 'D', 'E')` & `TEMPLATE_SAMPLE_ROWS` hanya 3 contoh (`CPNS`, `UTBK`) | Relatif wajar untuk template CSV, tetapi perlu dokumentasi/kolom `subject_code`, `topic_code`, `education_level_code`, `question_code`, `source`. |
| `config/permissions.py:4-14` | `ALL_ROLES = ('Participant', 'Author', 'Reviewer', 'Admin')` | Cukup untuk Fase 1, namun harus diperluas ke role scoped per organisasi di Fase 2 (`org_admin`, `teacher`, `proctor`, dll.). |

### 3.2 Sibling Frontend (`../giras-frontend` — catatan lintas-repo)

| Lokasi File & Baris | Bentuk Hard-Code | Masalah |
| --- | --- | --- |
| `../giras-frontend/src/app/pages/ProductCatalogPage.tsx:40-48` | `CATEGORY_FILTERS` (`CPNS`, `UTBK`, `KEDINASAN`, `SMA`, `SMP`, `SD`) | Filter katalog tidak membaca dari master API; jika admin menambah kategori PPPK/TKA/Corporate di DB, tab filter tidak muncul. |
| `../giras-frontend/src/domains/assessment/exam/pages/ExamListPage.tsx:31-39` | `CATEGORY_CHIPS` (`CPNS`, `UTBK`, `KEDINASAN`, `SD`, `SMP`, `SMA`) | Duplikasi daftar kategori hard-coded dan mencampur jenjang dengan kategori ujian. |
| `../giras-frontend/src/app/pages/ProfilePage.tsx:43-51` (+ `src/core/auth/auth.types.ts`) | `TARGET_OPTIONS` (7 pilihan tetap) | Harus dinamis mengikuti master `education_levels` / `exam_categories`. |
| `../giras-frontend/src/app/pages/LandingPage.tsx:79-88` | Array `categories` (8 kartu tetap: CPNS, PPPK, Kedinasan, UTBK, Ujian Sekolah, Psikotes, Tes Akademik, Corporate) | Statis di frontend, tidak sinkron dengan katalog aktif di database. |
| `../giras-frontend/src/domains/assessment/staff/pages/AIGenerationPage.tsx:43-50` & `staffApi.ts:21-25` & `constants/aiPresets.ts` | Daftar `exam_profile` & preset mapel/topik CPNS/UTBK/Sekolah hard-coded | Harus ditarik dari endpoint metadata/master database. |
| `../giras-frontend/src/app/pages/DashboardPage.tsx:119, 734` | Teks hard-code `'Semua Jenjang (SD • SMP • SMA • UTBK • Kedinasan • CPNS)'` | Menyebut daftar jenjang/ujian tetap di komponen UI. |

---

## 4. Risiko Teknis & Utang Teknis

### 4.1 Risiko Tinggi (Memblokir atau Merusak Integritas Data / Referensi)
1. **✅ [Selesai — Task 1.0] Kehilangan Metadata Saat Edit atau Branching Soal (`questions/services/authoring.py`, `questions/serializers.py`)**:
   - Sebelumnya `update_question_version` dan `create_new_question_version` menghilangkan `media_url`, `stimulus`, `expected_answer_text`, `numerical_tolerance`, dan `option_score` (beserta `media_url` opsi). Sudah diperbaiki dan diverifikasi oleh 5 unit test baru di `QuestionAuthoringPreservationTests` (64/64 test lulus).
   - **✅ [Selesai — Task 1.4] Normalizer `Decimal` di `questions/services/ai_generation.py`**: `normalize_question_payload` kini menerima `(int, float, Decimal)` secara native (tetap menolak `bool`/`NaN`/`Infinity`) sehingga `POST /api/questions/` langsung mendukung soal TKP berbobot via DRF `DecimalField`, dan helper workaround sementara di `authoring.py` telah dilepas.
2. **Ketidakpatuhan Label Resmi di UI & Seed Data (Risiko Hukum/Reputasi Bagian 14)**:
   - Teks `"RAPOR RESMI & SERTIFIKAT HASIL TRYOUT DIGITAL"` (`AttemptResultPage.tsx:119`), `"pembahasan resmi"`, dan `"Simulasi CAT BKN"` (`seed_demo.py:455`) bertentangan langsung dengan `AGENTS.md` dan Bagian 14.
3. **✅ [Selesai — Task 1.5] Central `AuditLog` Platform (`AGENTS.md` baris 18 & Bagian 11)**:
   - Model `AuditLog` (`accounts/migrations/0003_auditlog.py`) + service sanitasi PII `accounts/audit.py` + konteks IP/request ID di `config/middleware.py` telah terpasang pada `grade_attempt_response`, `approve_order_manually`/`cancel_order`, Admin CRUD paket/voucher/ujian, publikasi `AssessmentRevision`, `assign_role(..., actor=...)`, dan `deactivate_own_account`, lengkap dengan endpoint read-only berpaginasi `GET /api/admin/audit-logs/` (`IsAdminRole`) dan `AuditLogAdmin` immutable (79/79 test lulus).
4. **Ketidakmampuan Isolasi Tenant & Multi-Sesi (Blokir Fase 2 B2B)**:
   - Tidak adanya `Organization` dan `ExamSession` berarti membuka klien sekolah/bimbel saat ini akan mencampur bank soal, nilai peserta, dan jadwal antar institusi.
5. **✅ [Selesai — Task 1.10] Keterkaitan Referential `Attempt.participant` FK (`attempts/models.py`, `attempts/migrations/0010_attempt_participant_fk.py`)**:
   - Kolom `participant_id` telah dimigrasikan secara in-place aman (`SeparateDatabaseAndState` + `AlterField`, 0 orphan, 0 data loss, rollback terverifikasi) menjadi ForeignKey `Attempt.participant` (`ON DELETE SET NULL`), sehingga integritas referensial dijamin di DB dan query leaderboard dapat memakai `select_related('participant', 'participant__profile')`.

### 4.2 Risiko Menengah (Celah Fungsional & Skalabilitas)
6. **Fitur Deklaratif yang Belum Berfungsi (Dead/Partial Paths)**:
   - ✅ **[Selesai — Task 1.7]** `AssessmentSectionSnapshot.ScoringMethod.PENALTY` (`exams/models.py`) kini aktif diproses di `score_attempt` dengan `penalty_per_wrong` terkonfigurasi di level section & override item.
   - `Question.QuestionType.MATCHING` (`questions/models.py:289`) belum punya skema pasangan maupun scorer.
   - ✅ **[Selesai — Task 1.8]** `ItemStatistic.discrimination_index`, `ItemStatistic.item_total_correlation`, dan `DistractorStatistic.is_effective` kini dihitung oleh `calculate_ctt_analysis` (`attempts/services.py`).
   - `AssessmentSectionSnapshot.duration_minutes` tidak di-enforce pada timer attempt.
7. **✅ [Selesai — Task 1.7] Penanda Ragu-Ragu Persisten di Server (`AttemptResponse.is_marked_for_review`)**:
   - Status ragu-ragu kini tersimpan di server (`attempts/migrations/0009_attempt_exam_session_and_more.py`), diekspos pada `/questions/`, `/responses/`, dan `/result/`, mendukung pembaruan parsial non-destruktif tanpa menghapus jawaban tersimpan, dan tidak terkena penalti saat kosong.
8. **✅ [Selesai — Task 1.10] `get_is_owned` Cek `expires_at` & Zero N+1 pada Katalog Paket (`billing/serializers.py`)**:
   - `get_is_owned` kini mengecek `expires_at` (`Q(expires_at__isnull=True) | Q(expires_at__gt=now)`) dan men-cache set kepemilikan per user pada serializer context (query konstan tanpa N+1), sementara `get_exam_count` memakai hasil prefetch.
9. **Background Task Tidak Durable (`config/tasks.py:26-37`)**:
   - `threading.Thread(daemon=True)` bisa terpotong saat Gunicorn worker restart (`max_requests=1000`), sementara export CSV dan pengiriman email SMTP masih sinkron di HTTP request thread.
10. **Duplikasi Skema `Question` vs `QuestionVersion` (`questions/models.py:281-466`)**:
    - `Question` masih menyimpan mirror kolom konten + `QuestionOption` legacy sambil memiliki `exam` FK opsional dan `order`, yang berisiko drift jika ada kode yang memodifikasi `Question` langsung tanpa lewat `QuestionVersion`.
11. **✅ [Selesai — Task 1.9] REST API Master Data & Blueprint (Zero-Django-Admin)**:
    - Seluruh 10 entitas master (`Subject`, `Topic`, `Subtopic`, `Competency`, `LearningObjective`, `LearningIndicator`, `QuestionSource`, `Tag`, `QuestionStimulus`, `QuestionBank`) kini memiliki REST API berpaginasi di `/api/master/...`, dan `AssessmentBlueprint` + `BlueprintRule` (`version_label`, `regulation_reference`, `section_code`, `section_name`) kini memiliki REST API penuh di `/api/exams/blueprints/...` (89/89 test lulus).
12. **Duplikasi & Inkonsistensi Kecil**:
    - `ParticipantProfile.target_assessment` default model masih `CPNS` (`accounts/models.py:25`) padahal serializer/service memakai `GENERAL`.
    - ✅ **[Selesai — Task 1.7]** `start_or_resume_attempt` (`attempts/services.py`) kini mengunci & auto-expire attempt `IN_PROGRESS` kedaluwarsa, menolak duplikasi dengan `409 Conflict` (+ `active_attempt_id`), serta mendukung resume idempoten (`resume_if_active=True` → `200 OK`).
    - ✅ **[Selesai — Task 1.10]** `ExamLeaderboardAPIView` & `dashboard_service._compute_exam_leaderboard_rows` kini memakai `attempts/leaderboard_service.py` berbasis agregasi SQL (`GROUP BY`, `Max`, `COUNT(DISTINCT)`) sehingga memori Python konstan O(limit) saat Tryout Akbar.

---

## 5. Rekomendasi Prioritas Roadmap (Fase 1–4) & Rencana Detail Fase 1

### 5.1 Pemetaan Ringkas Roadmap Fase 1–4 (Referensi Bagian 9)

| Fase | Fokus Referensi | Kesiapan Saat Ini | Prioritas Utama |
| --- | --- | :---: | --- |
| **Fase 1 — Core & Market Validation** | Education + public tryout (SD/SMP/SMA, TKA, ujian sekolah, UTBK-SNBT, CPNS, PPPK, kedinasan; bank soal, paket, CBT, hasil) | **✅ 100% Backend Siap (11/11 task)** | Seluruh Task 1.0–1.10 di `giras-backend` tuntas & terverifikasi (**93/93 test lulus**, `ruff` bersih, rollback seluruh migrasi terverifikasi). Langkah berikutnya: penyesuaian `../giras-frontend` di sesi terpisah dan persiapan Fase 2 (Institutional B2B). |
| **Fase 2 — Institutional B2B** | Sekolah dan bimbel (multi-tenant, kelas/batch, guru/tutor, ujian institusi, laporan, ranking, langganan) | **~15% siap** | Entitas `Organization`, `OrganizationMember`, `ClassGroup`/cabang/batch, RBAC scoped per tenant & isolasi queryset, `ExamSession` penuh (jadwal per kelas, token, susulan/remedial), monitoring live pengawas, laporan per kelas/mapel, dan model `Subscription` B2B (seat/kuota). |
| **Fase 3 — Corporate & Training** | Perusahaan dan lembaga kursus (recruitment, technical test, pre/post-test, competency framework, HR reports) | **~5% siap** | Entitas kursus/modul/pre-post comparison, `JobRequisition`/kandidat/tahapan seleksi bertingkat, invitation token privat, tipe soal `MATCHING`/coding/case-study, laporan HR per posisi, dan sertifikat internal non-resmi. |
| **Fase 4 — Specialized Assessment** | Profesional & asesmen khusus (sertifikasi preparation, bahasa, TNI/POLRI preparation, minat-bakat, integrasi lanjutan) | **~5% siap** | `QuestionAsset` multi-media (audio listening TOEFL/IELTS/JLPT dengan batas putar), modul pencatatan progres non-CBT (kesamaptaan/kebugaran), asesmen minat/kepribadian non-diagnostik dengan profil skala, durable task queue (Celery/Redis), SSO/webhook publik & analitik IRT/adaptive. |

---

### 5.2 Rencana Task Kecil Berurutan — Fokus **Fase 1 (Core & Market Validation)**

Sesuai `AGENTS.md` (*satu task per sesi, migrasi aman tanpa data loss + rencana rollback, tidak menulis ulang fitur berjalan tanpa alasan jelas*), berikut pemecahan Fase 1 menjadi **11 task kecil berurutan** (Task 1.0 – Task 1.10):

| Urutan | Status | Task | Ruang Lingkup Utama | Estimasi Dampak | Estimasi Risiko & Mitigasi |
| :-: | :---: | --- | --- | --- | --- |
| **1.0** | ✅ Selesai | **Perbaikan Bug Data-Loss Authoring & Versioning Soal** | Perbaiki `update_question_version` & `create_new_question_version` (`questions/services/authoring.py`) + field aditif pada `QuestionVersionDetailSerializer` & `QuestionVersionUpdateSerializer` (`questions/serializers.py`) agar `media_url`, `stimulus`, `expected_answer_text`, `numerical_tolerance`, dan `option_score` (+ `media_url` opsi) selalu terjaga; 5 test reproduksi & kompatibilitas legacy di `questions/tests.py` (64/64 test lulus, `ruff` bersih, 0 migrasi). | **Tinggi** — Menutup bug kritis *silent data-loss* pada revisi & branching soal TKP/gambar/wacana/numerik. | **Rendah** — Tanpa perubahan skema DB; serializer murni aditif; `ai_generation.py` tidak disentuh. |
| **1.1** | ✅ Selesai | **Perbaikan Kepatuhan Label/Klaim Backend (Bagian 14)** | Ditambahkan `AssessmentStatus` (`OFFICIAL_REGULATION`, `PREPARATION_SIMULATION`, `INSTITUTIONAL_INTERNAL`, `ORGANIZATION_CUSTOM`), `disclaimer_text`, dan `get_effective_disclaimer()` pada `Exam` (`exams/migrations/0007`) & `TryoutPackage` (`billing/migrations/0003`), serializer aditif (`assessment_status_label`, `effective_disclaimer`), admin filter, pembersihan `seed_demo.py`, uji rollback (`exams 0006` & `billing 0002`), dan 3 unit test baru (**67/67 test lulus**, `ruff` bersih). | **Tinggi** — Menutup risiko hukum/klaim segera & memenuhi syarat wajib Bagian 14 di sisi backend. | **Rendah** — Migrasi aditif dengan default aman; rollback terverifikasi ke `exams 0006` & `billing 0002`. |
| **1.2** | ✅ Selesai | **Master Taxonomy Katalog Dinamis (Bagian 4 & 5)** | Ditambahkan model master `MarketCategory`, `EducationLevel`, `ExamType` (`questions/migrations/0008`) + relasi opsional pada `AssessmentCategory`, `Subject`, `Question`/`QuestionVersion`, `Exam` (`exams/migrations/0008`), dan `TryoutPackage` (`billing/migrations/0004`); Public API `GET /api/catalog/taxonomy/` (cached) + Admin CRUD 4 entitas + filter aditif pada katalog/ujian/soal + pemisahan `seed_demo.py`; uji rollback penuh (`billing 0003` → `exams 0007` → `questions 0007`) & 3 unit test baru (**70/70 test lulus**, `ruff` bersih). | **Tinggi** — Menghapus ketergantungan hard-code jenjang/kategori/tipe ujian di backend & membuka jalan frontend dinamis. | **Rendah** — Seluruh FK/M2M baru bersifat opsional; `AssessmentCategory` tetap dipertahankan; rollback penuh terverifikasi. |
| **1.3** | ✅ Selesai | **Hilangkan Hard-Code Profil Peserta & Profil AI Generator** | `ParticipantProfile` ditambah FK opsional `education_level` & `target_exam_category`, default `target_assessment` disamakan ke `GENERAL` & dilonggarkan (`accounts/migrations/0002`); profil AI dipindah ke model DB `ExamPromptProfile` (`questions/migrations/0009`) + Admin CRUD `/api/catalog/admin/prompt-profiles/` + dynamic lookup di `prompts.py` + `prompt_profiles` di `GET /api/questions/metadata/` + seed default terpisah (`TKA_SMA`, `UJIAN_SEKOLAH_*`, `PPPK_MANAJERIAL`); uji rollback (`accounts 0001`, `questions 0008`) & 2 test baru (**72/72 test lulus**, `ruff` bersih). | **Sedang-Tinggi** — Memenuhi larangan hard-code `AGENTS.md` & memungkinkan AI generator melayani PPPK, TKA, Ujian Sekolah, Corporate, dll. tanpa deploy kode. | **Rendah** — Kolom legacy `target_assessment` & fallback `EXAM_PROFILE_GUIDELINES` tetap dipertahankan; rollback penuh terverifikasi. |
| **1.4** | ✅ Selesai | **Kelengkapan Metadata Soal (5.1), Normalizer `Decimal` & Import Audit** | Ditambahkan `Question.code` unik via 3-step safe migration (`0010` nullable → `0011` backfill → `0012` unique, rollback terverifikasi ke `0009`), `estimated_time_seconds` & `valid_until` pada `Question`/`QuestionVersion`, `rights_owner` & `license_type` pada `QuestionSource`, alias `canonical_status` (`review`/`archived`) + filter query alias; perluasan `Decimal` di `ai_generation.py`; kelengkapan authoring M2M & `source_id`; kolom opsional + `QuestionStatusHistory` & `QuestionAuditLog(IMPORTED)` pada `import_service.py`; +3 unit test (**75/75 test lulus**, `ruff` bersih). | **Tinggi** — Memenuhi seluruh syarat metadata Bagian 5.1 & menutup celah `Decimal` pada manual create soal TKP serta audit trail import. | **Rendah** — 3-step migration zero data loss; rollback penuh `0012 → 0009` terverifikasi. |
| **1.5** | ✅ Selesai | **Central `AuditLog` Platform (Bagian 5 & 11)** | Ditambahkan model `AuditLog` (`accounts/migrations/0003_auditlog.py`, rollback terverifikasi ke `0002`), konteks `get_current_client_ip()` di `config/middleware.py`, service sanitasi sensitif/PII `accounts/audit.py` (`record_audit_log`), hooks pada `grade_attempt_response`, `approve_order_manually`/`cancel_order`, Admin CRUD `TryoutPackage`/`Voucher`/`VoucherBatch`/`Exam`, publish `AssessmentRevision`, `deactivate_own_account` (0 PII), dan `assign_role(..., actor=None)`; ditambahkan `GET /api/admin/audit-logs/` (`IsAdminRole`, berpaginasi & filter) + `AuditLogAdmin` read-only + 4 unit test baru di `accounts/test_audit.py` (**79/79 test lulus**, `ruff` bersih). | **Tinggi** — Memenuhi syarat tata kelola wajib `AGENTS.md` baris 18 & Bagian 11. | **Rendah** — Murni additive; payload sensitif/PII otomatis di-redaksi (`[REDACTED]`); rollback terverifikasi ke `accounts 0002`. |
| **1.6** | ✅ Selesai | **Mekanisme Pelaporan Soal Bermasalah & Penarikan Aman (Bagian 10)** | Ditambahkan model `QuestionIssueReport` + `QuestionAuditLog.Action` (`ISSUE_REPORTED`/`ISSUE_RESOLVED`) (`questions/migrations/0013_alter_questionauditlog_action_questionissuereport.py`, rollback terverifikasi ke `0012`); service `questions/services/issues.py` (validasi attempt selesai milik peserta, pelaporan langsung staf, anti-duplikat terbuka, transisi `OPEN/IN_REVIEW → RESOLVED/DISMISSED`, opsi penarikan aman `retire_version=True`, serta indikator `is_used_in_active_revision`/`active_revision_usages` pada `AssessmentRevision` `PUBLISHED`); REST API `GET/POST /api/questions/issues/` & `GET/PATCH /api/questions/issues/<id>/`, field read-only aditif pada `QuestionVersionDetailSerializer`, `QuestionIssueReportAdmin`, dan 3 unit test baru di `questions/test_issues.py` (**82/82 test lulus**, `ruff` bersih). | **Sedang-Tinggi** — Menutup gap Bagian 10 & KPI kualitas konten Bagian 13. | **Rendah** — Murni additive; tidak menyentuh alur pengerjaan aktif; snapshot ujian lama tetap immutable; rollback terverifikasi ke `questions 0012`. |
| **1.7** | ✅ Selesai | **Penyempurnaan CBT Engine: Ragu-Ragu Persisten, Negative Marking & Resume Guard** | Ditambahkan `AttemptResponse.is_marked_for_review` + sentinel pembaruan parsial di `save_attempt_response` (`attempts/migrations/0009`); `penalty_per_wrong` pada `AssessmentSectionSnapshot` & `AssessmentItemSnapshot` + pemrosesan `PENALTY` di `score_attempt` (clamping `percentage >= 0`, item kosong tanpa penalti); model `ExamSession` + `Exam.access_token` (`write_only`, ekspos `requires_token`) + `Attempt.exam_session` (`exams/migrations/0009`, rollback terverifikasi `attempts 0008` → `exams 0008`) + API `GET/POST /api/exams/<id>/sessions/` & `GET/PATCH /api/exams/sessions/<id>/`; resume guard `IN_PROGRESS` (`start_or_resume_attempt`, `409` dengan `active_attempt_id`, `resume_if_active=True` → `200 OK`); +3 test di `attempts/test_cbt_enhancements.py` (**85/85 test lulus**, `ruff` bersih). | **Tinggi** — Meningkatkan keandalan pengalaman kandidat & melengkapi fitur scoring yang sudah dideklarasikan di model. | **Sedang** — Perubahan pada `score_attempt` & `start_attempt` terisolasi dengan default netral (`penalty=0`, `is_marked_for_review=False`, `resume_if_active=False`); seluruh 85 test regresi lulus & rollback terverifikasi. |
| **1.8** | ✅ Selesai | **Laporan Diagnostik per Topik/Kompetensi & Lengkapi CTT Psikometri** | Ditambahkan modul `attempts/diagnostics.py` (0 N+1 query) + integrasi aditif `subject_diagnostics`, `topic_diagnostics`, `competency_diagnostics` (dan `subject_name`/`topic_name`/`competency_names` per item) pada `AttemptResultAPIView` serta `weakest_topics` pada `ParticipantDashboardSummaryAPIView`; dilengkapi `calculate_ctt_analysis` (`attempts/services.py`) untuk menghitung `discrimination_index` (Kelley upper-lower 27%), `item_total_correlation` (Pearson rest-of-test), dan `DistractorStatistic.is_effective` (`>=5%` & skor rest-of-test lebih rendah dari kunci); 0 migrasi baru + 2 test baru di `attempts/test_diagnostics_ctt.py` (**87/87 test lulus**, `ruff` bersih). | **Sedang-Tinggi** — Memberi nilai tambah belajar nyata bagi peserta (Bagian 6 & 10) dan mengaktifkan kolom CTT yang selama ini `NULL`. | **Rendah** — Murni read-only aggregation & pembaruan komputasi pada `AssessmentAnalysisRun` baru (0 perubahan skema DB; hasil lama tetap utuh). |
| **1.9** | ✅ Selesai | **REST API Manajemen Master Data & Blueprint (Zero-Django-Admin)** | Ditambahkan `AssessmentBlueprint.version_label` & `regulation_reference` serta `BlueprintRule.section_code` & `section_name` (`exams/migrations/0010`, rollback terverifikasi ke `0009`) + auto-section di `create_draft_revision_from_blueprint`; REST API CRUD berpaginasi & terfilter untuk seluruh 10 master data di `/api/master/...` (`questions/master_serializers.py`, `questions/master_views.py`) dan Blueprint/Rule di `/api/exams/blueprints/...` (`exams/blueprint_serializers.py`, `exams/blueprint_views.py`) dengan RBAC `IsInternalStaff`/`IsAuthorOrAdmin`/`IsAdminRole`; +2 test suite baru di `questions/test_master_data.py` & `exams/test_blueprints.py` (**89/89 test lulus**, `ruff` bersih). | **Sedang** — Memungkinkan tim konten & akademik mengelola seluruh katalog dan kisi-kisi tanpa masuk Django Admin. | **Rendah** — Murni additive endpoints dengan proteksi RBAC; rollback terverifikasi ke `exams 0009`. |
| **1.10** | ✅ Selesai | **Hardening Integritas & Skalabilitas Fase 1** | Diperbaiki `TryoutPackageSerializer.get_is_owned` (cek `expires_at` + eliminasi N+1 via context cache); ditambahkan `Order.Status.REFUNDED` (`billing 0005`), `AuditLog.Action.ORDER_REFUNDED` (`accounts 0004`), service `refund_order` & API `POST /api/billing/orders/<invoice>/refund/`; dioptimalkan leaderboard di SQL (`attempts/leaderboard_service.py` O(limit) memori); dimigrasikan in-place aman `Attempt.participant` FK (`attempts 0010`, 0 orphan, 0 data loss, rollback terverifikasi `attempts 0009`/`billing 0004`/`accounts 0003`); ditambahkan `scripts/test_restore_mysql.sh` (`bash -n` OK) & `docs/SOP_INSIDEN_UJIAN.md`; +4 test hardening baru di `billing/test_hardening.py` & `attempts/test_hardening.py` (**93/93 test lulus**, `ruff` bersih). | **Sedang-Tinggi** — Menutup utang teknis performa Tryout Akbar, mencegah bug akses paket kedaluwarsa, menjamin integritas referensial `Attempt`, dan menyediakan SOP/skrip uji restore. | **Sedang** — Migrasi FK in-place `SeparateDatabaseAndState` + `AlterField` tanpa `DROP COLUMN` telah diuji apply → rollback → re-apply dengan 0 data loss. |

---

## 6. Keputusan Final Pengguna (2026-12-09)

1. **Lokasi Dokumen Referensi**: ✅ Dipindahkan dari root ke `docs/REFERENSI_GIRAS.md`. `AGENTS.md` tidak diubah.
2. **Penamaan Status Soal**: ✅ Nilai enum `QuestionVersion.WorkflowStatus` di DB (`PENDING_REVIEW`, `RETIRED`) dipertahankan; cukup tambah label/alias tanpa breaking change.
3. **Koordinasi Frontend**: ✅ Fokus `giras-backend` terlebih dahulu. `../giras-frontend` tidak diubah dan dikerjakan di sesi terpisah nanti.
4. **Urutan Task Fase 1**: ✅ Disetujui dengan pemecahan perbaikan bug data-loss `questions/services/authoring.py` menjadi **Task 1.0** (✅ selesai) sebelum **Task 1.1 → 1.10**.
