# GIRAS Backend & Platform — Project Context (Handoff Notes)

Catatan konteks terkini project agar pekerjaan, pengembangan lanjutan, dan deployment dapat langsung dilanjutkan pada sesi berikutnya tanpa kehilangan konteks.

- **Tanggal catatan terakhir**: 2026-12-29 (pagi — sesi selesai, siap lanjut)
- **Branch**: `main`
- **Root backend**: `~/PROJECTS/GIRAS/giras-backend` (commit lokal terbaru `708198b` — **153/153 test OK** + **uncommitted** update default model `GEMINI_MODEL=gemini-3.5-flash-lite` & `PROJECT_CONTEXT.md`, belum di-push)
- **Sibling frontend**: `~/PROJECTS/GIRAS/giras-frontend` (commit lokal terbaru `2b5357d` + **uncommitted WIP** Multi-Page Publik & Unified `TopNavbar`, belum di-push)
- **Dokumen Sumber Kebenaran**:
  - `AGENTS.md` (aturan kerja, larangan hard-code, aturan Bagian 14, wajib rencana + persetujuan sebelum implementasi)
  - `docs/REFERENSI_GIRAS.md` (v1.0 — arah produk, katalog ujian, skema data, roadmap Fase 1–4, kepatuhan klaim Bagian 14)
  - `docs/GAP_ANALYSIS.md` (status audit & progres rinci seluruh task Fase 1, Fase 2, Fase 3 & Fase 4)
  - `docs/SOP_INSIDEN_UJIAN.md` & `docs/DEPLOYMENT.md`
- **Target utama produk**: Digital Assessment & CBT Platform Indonesia untuk **B2C & B2B** (satu core assessment engine reusable dengan katalog ujian modular: SD/SMP/SMA, TKA, Ujian Sekolah, UTBK-SNBT, CPNS, PPPK, Kedinasan, Sekolah, Bimbel, Corporate Recruitment, hingga Lembaga Kursus/Training & Specialized Assessment).

---

## Posisi Terkini & Titik Lanjut Sesi Berikutnya

### Status Keseluruhan Roadmap
| Fase | Backend (`giras-backend`) | Frontend (`../giras-frontend`) |
| --- | --- | --- |
| **Fase 1 — Core & Market Validation** | ✅ **100% Selesai** (Tasks `1.0`–`1.10`) | ✅ **100% Selesai** (Tasks `FE-1`–`FE-4`, commit `6cbc938`, 28/28 Vitest OK) |
| **Fase 2 — Institutional B2B (Sekolah & Bimbel)** | ✅ **100% Selesai** (Tasks `2.1`–`2.8` + sync `allow_public_ranking`, commit `cd8dd39`) | ✅ **100% Selesai** (Tasks `FE-2.1`–`FE-2.3`, commit `383ba43`, **14/14 file, 41/41 Vitest OK**) |
| **Fase 3 — Corporate & Training** | ✅ **100% Selesai** (Tasks `3.1`–`3.6`, **135/135 test OK**, rollback 14 migrasi Fase 3 OK) | ✅ **100% Selesai** (Tasks `FE-3.1`–`FE-3.3`, **17/17 file, 52/52 Vitest OK**, `lint`/`build` 0 error) |
| **Fase 4 — Specialized Assessment** | ✅ **100% Selesai** (Tasks `4.1`–`4.6`, **148/148 test OK**, rollback 13 migrasi Fase 4 OK) | ✅ **100% Selesai** (Tasks `FE-4.1`–`FE-4.3`, **21/21 file, 59/59 Vitest OK**, `lint`/`build` 0 error) |

### Cara Melanjutkan di Sesi Berikutnya
1. **Verifikasi & Commit Lokal Update Model Google AI Studio (`giras-backend` — uncommitted)**:
   - Pastikan server lokal `manage.py runserver` sudah di-restart agar `GEMINI_MODEL=gemini-3.5-flash-lite` di `.env` aktif di proses server, lalu uji generate 5 soal dari `http://localhost:5173/staff/ai-generation` (login `author_demo` atau `admin_demo`) dan cek alur `DRAFT → PENDING_REVIEW → APPROVED → PUBLISHED` di `/staff/questions`.
   - Jika sudah oke: jalankan full verifikasi backend (`ruff`/`check`/`makemigrations --check`/`spectacular --validate`/`test`) lalu buat **commit lokal** untuk perubahan model default (`config/settings.py`, `questions/views.py`, `questions/services/providers/google_ai_studio.py`, `.env.example`, `docs/DEPLOYMENT.md`, `PROJECT_CONTEXT.md`). *(Opsional: jalankan `chmod 600 .env` untuk memperketat permission file lokal.)*
2. **Lanjutkan & Finalisasi WIP Frontend (`giras-frontend` working tree — belum di-commit)**:
   - Konfirmasi ke user apakah perbaikan pergeseran horizontal navbar saat pindah `Solusi → Masuk` (`html { overflow-y: scroll; }` di `src/index.css` & `fontWeight: 700` konstan di `src/layouts/PublicNavLinks.tsx`) sudah 100% stabil di browser.
   - Jika sudah oke: hapus file legacy tidak terpakai `src/layouts/AppHeader.tsx`, jalankan full verifikasi (`npm run lint && npm test && npm run build`), lalu buat **commit lokal** di `giras-frontend` (JANGAN `git push` tanpa izin eksplisit).
3. **Diskusi Arsitektur Tertunda (ditunda sesuai permintaan user)**:
   - Evaluasi apakah perlu menambah model/field opsional **`GradeLevel` (Tingkat Kelas 1–12)** sebagai anak `EducationLevel` untuk segmen Sekolah (SD/SMP/SMA) agar filter kurikulum/katalog mendukung *Jenjang → Kelas → Mapel (`Subject`) → Bab (`Topic`) → Sub-bab (`Subtopic`)* secara eksplisit, sementara tetap `null`/tersembunyi untuk segmen CPNS/PPPK/Corporate (atau cukup memakai `EducationLevel` granular / `Tag` yang sudah ada).
4. **Roadmap Penguatan Backend (Production Hardening — bila diminta nanti)**:
   - ✅ **Tahap 1 (Pre-Launch Media)** selesai (`BE: 708198b`, `FE: 2b5357d`) — tinggal uji live container (`nginx -t` & HTTP `Range`) ketika Docker daemon aktif.
   - ⏳ **Tahap 2 (Production Hardening)**: durable task queue Celery + Redis (mengganti `threading.Thread` di `config/tasks.py`), cron retensi `purge_expired_operational_logs`, observability (Sentry + Prometheus metrics), penguatan SSRF redirect saat delivery webhook, dan pemisahan dependensi `prod`/`dev`.
   - ⏳ **Tahap 3 (Scale-Up)**: migrasi media ke S3/R2/GCS + Signed URL, upgrade ke Django 6.2 LTS, pisah step `migrate` untuk multi-replica, dan read-replica MySQL / ASGI selektif bila beban tryout serentak meningkat.
5. **Status Fondasi Proyek**: Seluruh **Roadmap Fase 1–4** + **Foto Profil Peserta (Avatar)** + **Font Poppins** + **Audit Frontend Batch 1–3** + **Perbaikan Serving `/media/` Produksi** sudah selesai, terverifikasi, dan ter-commit lokal di Backend (`708198b`, **153/153 test OK**, `ruff`/`check`/`makemigrations --check`/`spectacular --validate` 0 error, seluruh migrasi rollback-verified) maupun Frontend (`2b5357d`, **22/22 file, 61/61 Vitest OK**, `eslint`/`tsc`/`vite build` 0 error). Kedua repo belum di-push ke remote.
6. Tetap patuhi `AGENTS.md`: tulis rencana detail dulu → tunggu persetujuan user → implementasi per task kecil → verifikasi penuh (`ruff`/`check`/`makemigrations --check`/uji rollback/`spectacular --validate`/`test` untuk BE; `lint`/`test`/`build` untuk FE). Jangan pernah `git push` tanpa permintaan eksplisit user.

---

## Pekerjaan Pasca Fase 4 (Update Terakhir 2026-12-29 Pagi)

### 1. Foto Profil Peserta (Avatar) — ✅ Committed (`BE: 8b1a970`, `FE: b7430a8`)
- **Backend**: Tambah `ParticipantProfile.avatar_url` & `avatar_storage_path` (`accounts 0016`, rollback-verified), `accounts/avatar_service.py` (validasi image, auto-crop/resize 400×400 WebP, hapus EXIF), endpoint `POST/DELETE /api/auth/me/avatar/`, pembersihan file lama otomatis saat ganti/hapus/anonimisasi UU PDP, ikut diekspor di `GET /api/auth/me/export-data/`. Total test BE naik menjadi **151/151 OK**.
- **Frontend**: Upload & hapus foto profil di `ProfilePage.tsx`, tampil di `TopNavbar.tsx`, unit test `ProfileAvatar.test.tsx`.

### 2. Tipografi Poppins & Audit Frontend Lengkap (Batch 1–3) — ✅ Committed (`FE: b7430a8`)
- **Font Utama Poppins**: Self-hosted via `@fontsource/poppins` (latin 400–900) di `src/main.tsx`, `src/theme/typography.ts`, `src/index.css`.
- **Audit Frontend & Perbaikan Batch 1–3**:
  - **Batch 1 (P0)**: Perbaiki mismatch kontrak API (`CreateInvitationDialog` `stage_id`/`exam_id`, `ExamManagementPage` `AssessmentStatus`, `reviewOrgQuestion` `*_score`/`REVISION_REQUIRED`), hapus klaim `"simulasi CAT BKN"` dari `index.html`, perbaiki progress bar linear & konflik shortcut keyboard di `ExamAttemptPage`, hardening race condition JWT refresh & `FormData` Content-Type di `axios.ts`/`authStore.ts`/`env.ts`.
  - **Batch 2 (P1)**: Layout full-width untuk `ProfilePage` & `OrdersPage`, hapus padding ganda di `ExamListPage`, horizontal scroll tabel mobile, perbaikan responsive tablet/CTA landing, tambah `NotFoundPage` (`path: '*'`), role guard di `DashboardPage`/`B2CSubscriptionSection`/`OrgProctorMonitorPage`/`OrgSubscriptionPage`, perbaiki error/empty state & istilah non-dev Indonesia.
  - **Batch 3 (P2)**: Konfigurasi `QueryProvider` (`staleTime: 30_000`, `refetchOnWindowFocus: false`, no 4xx retry), normalisasi query key `useExams`, lazy-load KaTeX di `MathText.tsx` (`260.7 kB → 2.28 kB`), `manualChunks` di `vite.config.ts` (`index` `338 kB → 75 kB`), pindahkan `@tanstack/react-query-devtools` ke `devDependencies`, hardening `public/sw.js` (`giras-static-v2`) & `ErrorBoundary` (inline + `ChunkLoadError`), peningkatan CBT a11y, serta komponen reusable `ConfirmDialog.tsx`.
  - Verifikasi commit `b7430a8`: `eslint` 0 error, **22/22 file / 61/61 Vitest OK**, `tsc -b && vite build` 0 error.

### 3. Multi-Page Public Architecture & Unified Fixed `TopNavbar` — 🚧 WIP (Uncommitted di `giras-frontend`)
- **Pemecahan Landing Page menjadi Multi-Page** (perpindahan antar menu langsung ganti halaman, bukan smooth-scroll 1 halaman):
  - File baru: `src/app/pages/FeaturesPage.tsx` (`/fitur`), `src/app/pages/CategoriesPage.tsx` (`/kategori`, dinamis via `useCatalogTaxonomy()` → link `/packages?category=...`), `src/app/pages/SolutionsPage.tsx` (`/solusi`).
  - `src/app/pages/LandingPage.tsx` (`/`) diringkas khusus hero & ringkasan (`46.5 kB → 20.4 kB`).
  - `src/app/pages/ProductCatalogPage.tsx` (`/packages`) membaca query param `?search=` dan `?category=`.
  - `src/app/pages/LoginPage.tsx` & `RegisterPage.tsx` otomatis `<Navigate to="/app" replace />` bila user sudah login.
- **Unified `TopNavbar` Identik di Halaman Publik & Dashboard**:
  - File baru: `src/layouts/publicNav.ts` (`PUBLIC_NAVBAR_HEIGHT = 72`, `PUBLIC_NAV_ITEMS`), `src/layouts/BrandLogo.tsx`, `src/layouts/PublicNavLinks.tsx`, `src/layouts/PublicFooter.tsx`, `src/layouts/PublicLayout.tsx`, `src/layouts/TopNavbar.tsx`.
  - Satu komponen `TopNavbar` (`position: fixed`, tinggi `72px`, `zIndex: 1201`, inner container `maxWidth: 1480`) dipakai identik di `PublicLayout` dan `AppLayout`: kiri = Logo GIRAS + 5 menu (`Beranda`, `Paket Ujian`, `Fitur`, `Kategori`, `Solusi`), kanan = Search `TextField` (logged-in → `/exams?search=...`, guest → `/packages?search=...`) + CTA `Masuk`/`Daftar Gratis` (guest) atau `Dashboard` + pill Nama/Role/Avatar `34px` + Logout (logged-in).
  - `AppSidebar.tsx` desktop drawer dimulai di `top: 72px` tanpa logo duplikat; `AuthLayout.tsx` menggunakan `minHeight: calc(100vh - 72px)`.
  - **Fix pergeseran horizontal navbar** (`Solusi → Masuk`): `html { overflow-y: scroll; }` + `overflow-x: clip` di `src/index.css` dan `fontWeight: 700` konstan + `inset` box-shadow di `src/layouts/PublicNavLinks.tsx`.
  - **Status verifikasi terakhir**: `npm run lint && npm run build` lulus (exit code 0). Menunggu konfirmasi visual user di browser, penghapusan legacy `src/layouts/AppHeader.tsx`, full `npm test`, dan commit lokal.

### 4. Catatan Diskusi Domain: Sekolah vs CPNS (Untuk Referensi Sesi Berikutnya)
- Backend saat ini sudah mendukung **Sekolah** (`SD/SMP/SMA_SMK`, `UJIAN_SEKOLAH`, `TKA`, `UTBK`, `ClassGroup` rombel kelas, `Subject` Mapel → `Topic` Bab → `Subtopic` Sub-bab) **sekaligus CPNS** (`CPNS`, `PPPK`, `KEDINASAN`, TWK/TIU/TKP skor 1–5) karena seluruh relasi taksonomi di `questions/models.py` bersifat opsional (`null=True, blank=True`) dan dinamis.
- Catatan celah kecil yang baru dibahas: belum ada model terpisah **`GradeLevel` (Kelas 1–12)** sebagai anak dari `EducationLevel`. Opsi penambahan `GradeLevel` opsional akan dibahas bersama user pada sesi berikutnya.

### 5. Perbaikan Serving `/media/` Produksi & Hardening Nginx (Tahap 1) — ✅ Committed (`BE: 708198b`, `FE: 2b5357d`)
- **Backend (`708198b`)**:
  - Tambah `FILE_UPLOAD_PERMISSIONS = 0o644`, `FILE_UPLOAD_DIRECTORY_PERMISSIONS = 0o755`, dan `SERVE_MEDIA = _get_bool_env('DJANGO_SERVE_MEDIA', default=DEBUG)` di `config/settings.py` serta handler `_serve_media` di `config/urls.py` (`404` saat `SERVE_MEDIA=False` di produksi agar Gunicorn tidak melayani media; aktif opsional untuk mode standalone).
  - Mount `backend_media:/app/media:ro` pada service `frontend` (Nginx) di `docker-compose.prod.yml`, update `.env.example` & `docs/DEPLOYMENT.md` (termasuk panduan backup volume `backend_media`).
  - Tambah unit test `config/test_media_production.py` (upload & akses avatar WebP, gambar soal WebP, audio listening MP3, dan PDF dengan `DEBUG=False` + `SECURE_SSL_REDIRECT=True` + `HTTP_X_FORWARDED_PROTO=https`, verifikasi URL HTTPS, permission `0o644`, dan perilaku `SERVE_MEDIA=False` vs `True`). Total test BE naik menjadi **153/153 OK**; `docker compose config --quiet` lulus.
- **Frontend (`2b5357d`)**:
  - Update `nginx/default.conf`: pisahkan `location ^~ /media/` (`root /app; autoindex off; try_files $uri =404;` + dukungan native HTTP `Range` + cache 7 hari + header keamanan lengkap), naikkan `client_max_body_size 20m;` (mendukung audio hingga 15 MB), dan pertahankan header `X-Forwarded-Proto` dari proxy HTTPS di depannya via `map $http_x_forwarded_proto $forwarded_proto`.
  - *Catatan*: Docker daemon lokal sedang tidak aktif saat verifikasi, jadi uji live `nginx -t` / HTTP `Range` container dilakukan saat Docker daemon dinyalakan di host/staging.

### 6. Aktivasi Google AI Studio & Upgrade Model Default ke `gemini-3.5-flash-lite` — 🚧 Uncommitted di `giras-backend`
- **API Key & Keamanan**: `GEMINI_API_KEY` sudah diisi user di `giras-backend/.env`, terkonfirmasi ter-load ke `settings.GEMINI_API_KEY`, ter-ignore di `.gitignore` & `.dockerignore`, serta tidak pernah masuk histori Git.
- **Perbaikan Deprecation `gemini-2.5-flash` (`404 NOT_FOUND`)**: Google AI Studio menonaktifkan `gemini-2.5-flash` untuk user baru dan merekomendasikan `gemini-3.5-flash-lite`.
- **Update Kode & Verifikasi**: Default `GEMINI_MODEL` diperbarui ke `gemini-3.5-flash-lite` di `.env`, `.env.example`, `config/settings.py`, `questions/views.py`, `questions/services/providers/google_ai_studio.py`, dan `docs/DEPLOYMENT.md`. Uji live `generate_content` dengan `GeneratedQuestionBatchSchema` mengembalikan **`HTTP 200 OK`** (`parsed_count = 1`); `ruff check .`, `manage.py check`, dan `questions.tests` (**25/25 OK**) lulus. Menunggu uji generate 5 soal dari UI setelah restart `runserver` dan commit lokal di sesi berikutnya.

---

## Keputusan Arsitektur yang Sudah Disepakati Pengguna

### Fase 1
1. `REFERENSI_GIRAS.md` berada di `docs/REFERENSI_GIRAS.md`; `AGENTS.md` tidak diubah.
2. Nilai enum `QuestionVersion.WorkflowStatus` di DB (`PENDING_REVIEW`, `RETIRED`) dipertahankan; alias `canonical_status` (`review`, `archived`) disediakan secara aditif.
3. Kepatuhan Bagian 14 wajib dijaga (0 klaim resmi/sertifikat/IQ/CAT BKN/SNPMB; setiap `Exam` & `TryoutPackage` memiliki `assessment_status` + `effective_disclaimer`).

### Fase 2 (Institutional B2B)
1. **Urutan**: Backend **Tasks 2.1–2.8** selesai lebih dulu, diikuti Frontend **Tasks FE-2.1–FE-2.3** (keduanya ✅ 100% selesai).
2. **Multi-Organization Membership**: 1 `User` dapat tergabung di lebih dari 1 organisasi via `OrganizationMember`, dengan konteks tenant eksplisit pada URL (`/api/organizations/<org_id>/...`).
3. **CSV Student Import**: 2 mode dalam 1 file — menautkan akun eksisting **dan** auto-create akun baru (`must_change_password=True`, password acak sementara dikembalikan **sekali** di HTTP response dan tidak dicatat plaintext di `AuditLog`).
4. **Bank Soal Global untuk Institusi**: Institusi berlangganan dapat membaca & memakai soal `PLATFORM_PUBLIC` (`PUBLISHED`) secara *read-only* di ujian internalnya, dikontrol `SubscriptionPlan.can_use_platform_bank`.

### Fase 3 (Corporate & Training)
1. **Urutan**: Selesaikan Backend **Tasks `3.1`–`3.6`** terlebih dahulu, lalu lanjut Frontend **Tasks `FE-3.1`–`FE-3.3`**.
2. **Pemisahan App Django**: Domain Corporate dipisahkan pada app **`corporate/`** (Tasks `3.1`–`3.3`) dan domain Lembaga Kursus/Pelatihan pada app **`training/`** (Tasks `3.4`–`3.5`) agar modular sesuai Bagian 12.
3. **Role Scoped Baru**: `OrganizationMember.Role` diperluas dengan `HR_RECRUITER` (*HR / Recruiter*) & `TRAINER` (*Instruktur / Trainer*) beserta permission classes `IsOrgHRStaff` & `IsOrgTrainerStaff`.
4. **Kandidat Eksternal vs Anggota Organisasi**: Kandidat rekrutmen yang masuk lewat private `AssessmentInvitation` **tidak** dijadikan `OrganizationMember` (agar terisolasi dari portal internal perusahaan), melainkan mengakses ujian `ORG_ONLY` secara aman lewat `start_or_resume_attempt(..., bypass_org_membership_check=True)` dan `ExamDetailAPIView` (berbasis kepemilikan `Attempt`). Akun eksisting dilindungi guard anti-takeover (`401` jika belum login).

---

## Ringkasan Arsitektur Backend (Django 6.1 + DRF 3.18 + MySQL 8.0)

- **`config`**: JWT auth (username/email + token blacklist), RBAC 4 role global (`Participant`, `Author`, `Reviewer`, `Admin`), rate throttling, OpenAPI 3 (`drf-spectacular`), server-side pagination, background tasks, Redis versioned cache, `RequestIDAndTimingMiddleware`, WhiteNoise, `/api/health/` & `/api/health/ready/`.
- **`accounts`**: Registrasi publik & `ParticipantProfile` (`education_level`, `target_exam_category`, `must_change_password`, `allow_public_ranking` writable via `PATCH /api/auth/me/`, serta `avatar_url`/`avatar_storage_path` 400×400 WebP via `POST/DELETE /api/auth/me/avatar/`), verifikasi email, reset/ubah password, penonaktifan & anonimisasi UU PDP (+ cleanup file avatar), **Export Data Pribadi JSON / Hak Portabilitas UU PDP** (`GET /api/auth/me/export-data/`), **Retention Command** (`manage.py purge_expired_operational_logs`), serta **Central `AuditLog`** (`GET /api/admin/audit-logs/`).
- **`organizations`** *(Fase 2 + Fase 3 roles + Fase 4 Integrasi)*: `Organization`, `OrganizationBranch`, `OrganizationMember` (7 role: `ORG_ADMIN`, `PRINCIPAL`, `TEACHER`, `PROCTOR`, `HR_RECRUITER`, `TRAINER`, `STUDENT`), `ClassGroup`, `ClassGroupMember`, RBAC scoped (`IsOrgMember`, `IsOrgStaff`, `IsOrgTeachingStaff`, `IsOrgReportingRole`, `IsOrgHRStaff`, `IsOrgTrainerStaff`, `IsOrgAdmin`), bulk CSV import anggota, **API Keys SHA-256 & Signed Webhooks (`HMAC-SHA256` + SSRF guard HTTPS-only)** (`OrganizationAPIKey`, `OrganizationWebhookEndpoint`, `WebhookDeliveryLog`), dan security hardening tests.
- **`corporate`** *(Fase 3, Tasks `3.1`–`3.3`)*:
  - `JobRequisition`, `RecruitmentStage` (`CBT_EXAM`, `TECHNICAL_CASE`, `INTERVIEW`, `PRACTICAL`, `PORTFOLIO`), `CandidateApplication`, CSV bulk import kandidat (`corporate/services.py`, `corporate/views.py`).
  - `AssessmentInvitation` (`corporate/invitation_service.py`, `corporate/invitation_views.py`, `corporate/public_urls.py`) dengan token privat berbatas waktu, auto-provision kandidat baru + JWT, anti-takeover guard untuk akun terdaftar, revoke/resend, dan sinkronisasi status otomatis.
  - `RequisitionCompetencyTarget` (`corporate/report_service.py`, `corporate/report_serializers.py`, `corporate/report_views.py`): framework target kompetensi berbobot per lowongan, laporan HR per posisi (`hr-report/`: skor per tahap CBT/Non-CBT, matriks kompetensi, *Competency Fit Score*, `fit_band` indikatif, disclaimer tata kelola Bagian 11/14), dan export CSV Excel-ready dengan sanitasi *formula injection*.
- **`training`** *(Fase 3, Tasks `3.4`–`3.5`)*:
  - `TrainingProgram` (pre-test/post-test/passing threshold, kategori & level bebas configurable), `TrainingModule` (`LESSON`, `QUIZ`, `PRACTICAL_EVAL`, `FINAL_EVAL`), `TrainingEnrollment` (individual & bulk `ClassGroup`, sinkronisasi batch O(1) SQL attempt pre/post/modul), `AuditLog`, serta portal peserta `/my-trainings/`.
  - Analitik *Learning Gain* (`Pre-Test` vs `Post-Test` + Hake's normalized gain + export CSV anti-formula-injection) & `InternalCertificate` non-resmi patuh Bagian 14 (immutable snapshot, eligibility check, revoke, `/my-certificates/`, dan verifikasi publik `/api/certificates/verify/<code>/` tanpa PII sensitif).
- **`profiling`** *(Baru — Fase 4, Task `4.3`)*:
  - Multi-Dimensional Non-Diagnostic Profiling (`AssessmentDimension`, `DimensionInterpretationBand`, `QuestionOptionDimensionWeight`, `AttemptDimensionProfile`) — zero hard-code, tenant-safe, snapshot immutable `dimension_weights_snapshot` saat publish, agregasi otomatis saat `score_attempt`, dan wajib disclaimer non-diagnostik Bagian 14.
- **`readiness`** *(Baru — Fase 4, Task `4.4`)*:
  - Non-CBT Readiness Trackers (`ReadinessTrack`, `ReadinessMetricDefinition` dengan tipe `NUMERIC`/`CHECKLIST`/`GRADE_AVG`, `ParticipantReadinessEntry`) untuk latihan kesamaptaan/kebugaran, checklist berkas/wawancara, serta pemetaan portofolio SNBP — O(1) SQL summary, `is_cbt_replacement=False` dan disclaimer Bagian 14.
- **`questions`**: Master taxonomy dinamis (`MarketCategory`, `EducationLevel`, `ExamType`, `AssessmentCategory`, `ExamPromptProfile`), 10 master data REST API (`/api/master/...`), bank soal berversi (`QuestionVersion` SSoT + `Question.code` unik + metadata 5.1), **`QuestionAsset` multi-media** (audio listening MP3/OGG/WAV/M4A/WebM + `max_plays`, PDF, auto-WebP image dengan validasi magic-byte & cloning otomatis saat branching), isolasi konten multi-tenant (`ContentVisibility` + `questions/org_views.py`), `QuestionIssueReport`, upload WebP, bulk import CSV/XLSX, review ber-rubrik, dan AI Question Generator (Gemini).
- **`exams`**: Manajemen ujian (`ExamVisibility`: `PUBLIC`/`ORG_ONLY`, `AssessmentStatus` Bagian 14, `access_token`, `instructions`, `navigation_mode` `FREE`/`LINEAR_LOCKED_SECTION`, `scaling_config`), `AssessmentBlueprint` + REST API, immutable `AssessmentRevision` (+ `AssessmentAssetSnapshot` & `dimension_weights_snapshot`), `ExamSession` (`REGULAR`/`MAKEUP`/`REMEDIAL`), leaderboard SQL terisolasi tenant + privasi `allow_public_ranking`, dan `exams/org_views.py`.
- **`attempts`**: CBT engine (single/multi/TKP option-score/short-answer/numerical/essay/matching partial & exact, `PENALTY` negative marking, ragu-ragu persisten, resume guard `409 Conflict`, bypass aman khusus invitation terverifikasi), **listening audio `AttemptAssetPlayLog` row-locked (`max_plays`)**, **per-section server timer & linear section lock (`AttemptSectionProgress`)**, **`ScaledScore` (`LINEAR_RANGE`/`MULTIPLIER`) & Score Distribution histogram/quartiles**, heartbeat (`POST /api/attempts/<id>/heartbeat/`), Live Proctor Monitor & Incident Controls (`monitor`, `extend-time`, `force-submit`), Antrean Koreksi Uraian Per Tenant, Laporan Akademik Institusi/Ranking/Export CSV, diagnostik mapel/topik/kompetensi, dan CTT lengkap.
- **`billing`**: Katalog paket B2C (`TryoutPackage`), `Voucher` + batch generator, `Order` (termasuk `REFUNDED`), `ManualTransferProvider` & `MidtransSnapProvider`, Executive Analytics, **Langganan Berkala B2C (`B2CSubscriptionPlan`, `UserSubscription` khusus ujian `PUBLIC`)**, serta Monetisasi B2B (`SubscriptionPlan`, `OrganizationSubscription`, penegakan kuota seat/staf/ujian & `can_use_platform_bank`).

---

## Ringkasan Endpoint API Utama

### Health, Docs, Auth, Audit & Taxonomy
```text
GET  /api/health/ | /api/health/ready/
GET  /api/schema/ | /api/docs/ | /api/redoc/
POST /api/auth/register/ | token/ | token/refresh/ | logout/
GET/PATCH /api/auth/me/                                    (termasuk must_change_password, allow_public_ranking, avatar_url)
POST/DELETE /api/auth/me/avatar/                           (Upload WebP 400x400 + EXIF strip / hapus foto profil peserta)
GET  /api/auth/me/export-data/                             (Hak Portabilitas Data UU PDP — throttled + AuditLog)
POST /api/auth/verify-email/ | resend-verification/ | password-reset/ | password-reset/confirm/ | change-password/ | deactivate-account/
GET  /api/admin/audit-logs/
GET  /api/catalog/taxonomy/
GET/POST /api/catalog/admin/<market-categories|education-levels|exam-categories|exam-types|prompt-profiles>/
GET/POST /api/master/<subjects|topics|subtopics|competencies|learning-objectives|learning-indicators|sources|tags|stimuli|question-banks>/
```

### Billing B2C & Langganan B2B (`/api/billing/`)
```text
GET  /api/billing/packages/ | /packages/<slug>/
POST /api/billing/vouchers/validate/ | /redeem/
GET/POST /api/billing/orders/ | /orders/<inv>/confirm-transfer/ | approve/ | cancel/ | refund/
POST /api/billing/webhooks/midtrans/
GET/POST /api/billing/admin/packages/ | vouchers/ | vouchers/batch/ | analytics/
GET  /api/billing/subscription-plans/
GET/POST /api/billing/admin/subscription-plans/ (+ PATCH /<plan_id>/)
GET/POST /api/billing/admin/org-subscriptions/  (+ PATCH /<sub_id>/)
GET  /api/billing/b2c-plans/                    | GET/POST /api/billing/my-subscriptions/ (+ POST /<id>/cancel/)
GET/POST /api/billing/admin/b2c-plans/          | GET/POST /api/billing/admin/user-subscriptions/
```

### Bank Soal, Ujian, Attempt, Profiling & Readiness (`/api/questions/`, `/api/exams/`, `/api/attempts/`, `/api/profiling/`, `/api/readiness/`)
```text
POST /api/questions/ | media/upload/ | import/ | ai-generation/
GET/POST /api/questions/assets/ (+ DELETE /<asset_id>/) | GET/POST /api/organizations/<org_id>/assets/
GET  /api/questions/import/template/ | metadata/ | versions/ | issues/
GET/POST /api/exams/ | /exams/<id>/leaderboard/ | /exams/<id>/revisions/ | /exams/<id>/sessions/ | /exams/blueprints/
GET  /api/attempts/dashboard-summary/ | /me/ | /exams/<id>/score-distribution/
POST /api/attempts/exams/<id>/start/
GET  /api/attempts/<id>/questions/ | /result/
PUT  /api/attempts/<id>/responses/ | POST /submit/ | POST /heartbeat/ | POST /proctoring-events/
POST /api/attempts/<id>/assets/<asset_id>/play/ | POST /api/attempts/<id>/sections/<section_id>/advance/
GET/POST /api/profiling/dimensions/ (+ bands/, /api/organizations/<org_id>/profiling/dimensions/)
GET  /api/readiness/tracks/ | GET/POST /api/readiness/entries/ (+ DELETE /<id>/) | GET/POST /api/readiness/admin/tracks/
```

### Portal Institusi & Corporate Multi-Tenant (`/api/organizations/` & `/api/invitations/`)
```text
GET/POST /api/organizations/                               Daftar org user (Admin: semua org + create org)
GET/PATCH /api/organizations/<org_id>/
GET/POST /api/organizations/<org_id>/branches/             (+ PATCH /<branch_id>/)
GET/POST /api/organizations/<org_id>/members/              (+ PATCH /<member_id>/, import-template/, import/)
GET/POST /api/organizations/<org_id>/classes/              (+ PATCH /<class_id>/ & /<class_id>/members/)
GET/POST /api/organizations/<org_id>/question-banks/ | stimuli/ | questions/ | questions/import/
GET/POST /api/organizations/<org_id>/exams/ | /exams/<id>/revisions/ | /exams/<id>/sessions/ | /my-sessions/
GET  /api/organizations/<org_id>/sessions/<session_id>/monitor/
POST /api/organizations/<org_id>/attempts/<attempt_id>/extend-time/ | force-submit/
GET  /api/organizations/<org_id>/grading-queue/ | /sessions/<session_id>/grading-queue/
POST /api/organizations/<org_id>/attempts/<attempt_id>/responses/<response_id>/grade/
GET  /api/organizations/<org_id>/reports/overview/ | ranking/ | students/<user_id>/
GET  /api/organizations/<org_id>/sessions/<session_id>/export-csv/
GET  /api/organizations/<org_id>/subscription/
GET/POST /api/organizations/<org_id>/requisitions/         (+ GET/PATCH /<req_id>/)
GET/POST /api/organizations/<org_id>/requisitions/<req_id>/stages/      (+ PATCH/DELETE /<stage_id>/)
GET/POST /api/organizations/<org_id>/requisitions/<req_id>/candidates/  (+ GET/PATCH /<id>/, import-template/, import/)
GET/POST /api/organizations/<org_id>/requisitions/<req_id>/invitations/
POST /api/organizations/<org_id>/invitations/<inv_id>/revoke/ | resend/
GET/POST /api/organizations/<org_id>/requisitions/<req_id>/competencies/ (+ PATCH/DELETE /<target_id>/)
GET  /api/organizations/<org_id>/requisitions/<req_id>/hr-report/ | hr-report/export-csv/
GET/POST /api/organizations/<org_id>/trainings/            (+ GET/PATCH /<program_id>/)
GET/POST /api/organizations/<org_id>/trainings/<program_id>/modules/    (+ PATCH/DELETE /<module_id>/)
GET/POST /api/organizations/<org_id>/trainings/<program_id>/enrollments/ (+ PATCH/DELETE /<enrollment_id>/)
GET  /api/organizations/<org_id>/my-trainings/
GET  /api/organizations/<org_id>/trainings/<program_id>/analytics/ | analytics/export-csv/
GET/POST /api/organizations/<org_id>/trainings/<program_id>/certificates/
POST /api/organizations/<org_id>/certificates/<cert_id>/revoke/
GET  /api/organizations/<org_id>/my-certificates/
GET  /api/organizations/<org_id>/exams/<exam_id>/score-distribution/
GET/POST /api/organizations/<org_id>/api-keys/             (+ POST /<key_id>/revoke/)
GET/POST /api/organizations/<org_id>/webhooks/             (+ PATCH/DELETE /<wh_id>/, POST /test/, GET /deliveries/)
GET  /api/certificates/verify/<certificate_code>/          (Publik throttled — verifikasi sertifikat non-resmi tanpa PII)
GET  /api/invitations/<token>/                             (Publik throttled — preview undangan & disclaimer)
POST /api/invitations/<token>/start/                       (Publik/Auth throttled — mulai/resume CBT kandidat)
```

---

## Peta Progres Fase 3 — Corporate & Training

### Backend (`giras-backend`)
| Task | Status | Ruang Lingkup Utama |
| --- | :---: | --- |
| **3.1** | ✅ **Selesai** | Role `HR_RECRUITER` & `TRAINER`, `IsOrgHRStaff`/`IsOrgTrainerStaff`, app `corporate/` (`JobRequisition`, `RecruitmentStage`, `CandidateApplication`), CRUD + CSV bulk import kandidat + `AuditLog` + rollback OK (120/120 test). |
| **3.2** | ✅ **Selesai** | `AssessmentInvitation`, HR create/revoke/resend, publik `GET/POST /api/invitations/<token>/`, auto-provision kandidat baru + JWT, anti-takeover guard akun eksisting, bypass aman CBT `ORG_ONLY` tanpa membership org + rollback OK (**123/123 test**). |
| **3.3** | ✅ **Selesai** | `RequisitionCompetencyTarget` (`corporate 0003`) + `AuditLog` (`accounts 0011`), CRUD target kompetensi berbobot + fallback M2M, Laporan HR per posisi (`hr-report/`: skor per tahap CBT/Non-CBT, *Competency Fit Score*, `fit_band` indikatif, disclaimer Bagian 11/14), Export CSV anti-formula-injection + rollback OK (**126/126 test**). |
| **3.4** | ✅ **Selesai** | App baru `training/` (`TrainingProgram`, `TrainingModule`, `TrainingEnrollment`, `training 0001`) + 4 aksi `AuditLog` (`accounts 0012`), enroll individu & bulk `ClassGroup` terisolasi tenant, sinkronisasi batch O(1) SQL pre/post/modul, REST API manajemen (`IsOrgTrainerStaff`) & `/my-trainings/` (`IsOrgMember`) + rollback OK (**129/129 test**). |
| **3.5** | ✅ **Selesai** | Analitik `Pre-Test` vs `Post-Test` (*Learning Gain* + Hake's normalized gain + CSV anti-formula-injection) & `InternalCertificate` (`training 0002`, `accounts 0013`) non-resmi patuh Bagian 14 (immutable snapshot, eligibility + `force`, revoke, `/my-certificates/`, verifikasi publik `/api/certificates/verify/<code>/` tanpa PII) + rollback OK (**131/131 test**). |
| **3.6** | ✅ **Selesai** | Aktivasi tipe soal `MATCHING` (`match_target` di `questions 0015`, `match_target_snapshot` di `exams 0012`, `matching_answers` di `attempts 0013`, CBT zero-leak `matching_targets`, auto-scorer `MATCHING_PARTIAL`/`MATCHING_EXACT`, pembahasan & diagnostik) + Security Audit IDOR Matrix & Anti-N+1 O(1) (`organizations/test_phase3_security.py`) + uji rollback penuh seluruh 14 migrasi Fase 3 → Fase 2 → HEAD (**135/135 test OK**). |

### Frontend (`../giras-frontend`)
| Task | Status | Ruang Lingkup Utama |
| --- | :---: | --- |
| **FE-3.1** | ✅ **Selesai** | Sync role `HR_RECRUITER`/`TRAINER`, Portal Rekrutmen Corporate (`/org/:orgId/recruitment`: lowongan, tahapan CBT/Non-CBT, kandidat + CSV import, undangan privat + salin link, Competency Framework & Laporan HR + Export CSV + disclaimer Bagian 11/14) & halaman publik `/invite/:token` (anti-takeover login guard + auto-provision JWT) (**15/15 file, 46/46 Vitest OK**, `lint`/`build` 0 error). |
| **FE-3.2** | ✅ **Selesai** | Portal Training & Kursus (`/org/:orgId/training`: program, modul CBT/Non-CBT, peserta individu/batch `ClassGroup`, analitik *Learning Gain* + Export CSV, penerbitan/pencabutan & preview cetak Sertifikat Internal Non-Resmi), portal peserta (`/org/:orgId/my-trainings`), dan halaman verifikasi publik (`/verify-certificate/:code` tanpa PII + disclaimer Bagian 14) (**16/16 file, 50/50 Vitest OK**, `lint`/`build` 0 error). |
| **FE-3.3** | ✅ **Selesai** | Dukungan end-to-end tipe soal `MATCHING`: TypeScript + `attemptStore` + offline queue (`matching_answers`/`matching_targets`/`correct_matching_pairs`), editor 2 kolom & tampilan reviewer di `QuestionReviewPage` & `OrgQuestionBankPage`, dropdown interaktif CBT player (`AttemptQuestionCard` + `ExamAttemptPage`), tabel perbandingan Premis/Jawaban/Kunci di `AttemptResultPage`, unit test Vitest, serta sinkronisasi dokumentasi Fase 3 (**17/17 file, 52/52 Vitest OK**, `lint`/`build` 0 error). |

---

## Peta Progres Fase 4 — Specialized Assessment

### Backend (`giras-backend`)
| Task | Status | Ruang Lingkup Utama |
| --- | :---: | --- |
| **4.1** | ✅ **Selesai** | `QuestionAsset` multi-media (`questions 0016`, `exams 0013`–`0014`, `attempts 0014`–`0015`): validasi magic-byte MP3/OGG/WAV/M4A/WebM/PDF/auto-WebP, `max_plays` row-locked (`POST /api/attempts/<id>/assets/<id>/play/`), cloning saat branching, immutable `AssessmentAssetSnapshot`, dan O(1) prefetch (**138/138 test**). |
| **4.2** | ✅ **Selesai** | Per-Section Server Timer & Linear Section Lock (`Exam.instructions`/`navigation_mode`/`scaling_config`, `exams 0015`, `AttemptSectionProgress` & `scaled_score_label`, `attempts 0016`), `POST .../sections/<id>/advance/`, `ScaledScore` (`LINEAR_RANGE`/`MULTIPLIER`), dan Score Distribution histogram/quartiles (`score-distribution/`) (**140/140 test**). |
| **4.3** | ✅ **Selesai** | App baru `profiling/` (`AssessmentDimension`, `DimensionInterpretationBand`, `QuestionOptionDimensionWeight`, `AttemptDimensionProfile`, `profiling 0001`, `exams 0016`): profil multi-dimensi non-diagnostik patuh Bagian 14, zero hard-code, immutable snapshot, agregasi otomatis di `score_attempt` (**142/142 test**). |
| **4.4** | ✅ **Selesai** | App baru `readiness/` (`ReadinessTrack`, `ReadinessMetricDefinition`, `ParticipantReadinessEntry`, `readiness 0001`): tracker Non-CBT kesamaptaan/kebugaran, checklist berkas/wawancara & pemetaan portofolio SNBP (`NUMERIC`/`CHECKLIST`/`GRADE_AVG`), O(1) SQL summary, `is_cbt_replacement=False` + disclaimer Bagian 14 (**143/143 test**). |
| **4.5** | ✅ **Selesai** | Langganan Berkala B2C (`B2CSubscriptionPlan`, `UserSubscription`, `billing 0007`, `accounts 0014`, khusus ujian `PUBLIC`), Hak Portabilitas Data UU PDP (`GET /api/auth/me/export-data/`), dan management command retensi `purge_expired_operational_logs` (`--days` min 30, `--dry-run`) (**145/145 test**). |
| **4.6** | ✅ **Selesai** | Integrasi Organisasi (`OrganizationAPIKey` SHA-256 tampil sekali, `OrganizationWebhookEndpoint` + `WebhookDeliveryLog`, `HMAC-SHA256` + SSRF guard HTTPS-only, `organizations 0003`, `accounts 0015`), Security Audit & Anti-N+1 (`organizations/test_phase4_security.py`), serta uji rollback penuh seluruh 13 migrasi Fase 4 → Fase 3 → HEAD (**148/148 test OK**). |

### Frontend (`../giras-frontend`)
| Task | Status | Ruang Lingkup Utama |
| --- | :---: | --- |
| **FE-4.1** | ✅ **Selesai** | `ListeningAudioPlayer` (`max_plays` server-enforced), `QuestionAssetsPanel` (multi-media authoring), `ExamAttemptPage` (modal instruksi, stepper `LINEAR_LOCKED_SECTION` + konfirmasi kunci seksi, keyboard shortcuts `←`/`→`, `A-E`/`1-5`, `R`), `scaled_score` di `AttemptResultPage`, dan `ScoreDistributionCard` di `ExamManagementPage` (**19/19 file, 55/55 Vitest OK**, `lint`/`build` 0 error). |
| **FE-4.2** | ✅ **Selesai** | `DimensionProfileCard` (grafik profil multi-dimensi non-diagnostik + disclaimer Bagian 14 di `AttemptResultPage`) dan portal Non-CBT `ReadinessPortalPage` (`/readiness` — kesamaptaan, checklist berkas, pemetaan SNBP, entri progres & ringkasan delta/target) (**20/20 file, 57/57 Vitest OK**, `lint`/`build` 0 error). |
| **FE-4.3** | ✅ **Selesai** | Hak Portabilitas Data UU PDP (unduh JSON di `ProfilePage`), Langganan Berkala B2C (`B2CSubscriptionSection` di `OrdersPage`), Tab Integrasi & Webhook Organisasi (`OrgIntegrationsTab` di `OrgManagementPage` — buat/cabut API Key & Webhook + test ping + log pengiriman), unit test Vitest, dan sinkronisasi dokumentasi menandai Fase 1–4 100% selesai (**21/21 file, 59/59 Vitest OK**, `lint`/`build` 0 error). |

---

## Perintah Verifikasi Cepat

### Backend (`giras-backend`)
```bash
.venv/bin/ruff check .
.venv/bin/python manage.py check
.venv/bin/python manage.py makemigrations --check --dry-run
.venv/bin/python manage.py spectacular --validate --file /dev/null
.venv/bin/python manage.py test --noinput   # 153/153 OK
```

### Frontend (`../giras-frontend`)
```bash
npm run lint    # ESLint 0 error
npm run test    # Vitest (saat ini 22/22 file, 61/61 tests OK)
npm run build   # tsc -b && vite build
```
