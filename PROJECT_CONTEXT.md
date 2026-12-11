# GIRAS Backend & Platform — Project Context (Handoff Notes)

Catatan konteks terkini project agar pekerjaan, pengembangan lanjutan, dan deployment dapat langsung dilanjutkan pada sesi berikutnya tanpa kehilangan konteks.

- **Tanggal catatan terakhir**: 2026-12-11
- **Branch**: `main`
- **Root backend**: `/home/androidlinux/PROJECT GIRAS/giras-backend` (commit lokal terbaru sebelum catatan ini: `bd1aec1`, belum di-push)
- **Sibling frontend**: `/home/androidlinux/PROJECT GIRAS/giras-frontend` (commit lokal terbaru: `6cbc938`, belum di-push)
- **Dokumen Sumber Kebenaran**:
  - `AGENTS.md` (aturan kerja, larangan hard-code, aturan Bagian 14, wajib rencana + persetujuan sebelum implementasi)
  - `docs/REFERENSI_GIRAS.md` (v1.0 — arah produk, katalog ujian, skema data, roadmap Fase 1–4, kepatuhan klaim Bagian 14)
  - `docs/GAP_ANALYSIS.md` (status audit & progres rinci seluruh task Fase 1 & Fase 2)
  - `docs/SOP_INSIDEN_UJIAN.md` & `docs/DEPLOYMENT.md`
- **Target utama produk**: Digital Assessment & CBT Platform Indonesia untuk **B2C & B2B** (satu core assessment engine reusable dengan katalog ujian modular: SD/SMP/SMA, TKA, Ujian Sekolah, UTBK-SNBT, CPNS, PPPK, Kedinasan, Sekolah, Bimbel, hingga Corporate/Training di fase lanjut).

---

## Posisi Terkini & Titik Lanjut Sesi Berikutnya

### Status Keseluruhan Roadmap
| Fase | Backend (`giras-backend`) | Frontend (`../giras-frontend`) |
| --- | --- | --- |
| **Fase 1 — Core & Market Validation** | ✅ **100% Selesai** (Tasks `1.0`–`1.10`, commits `b018c53`, `607ada1`, `e2e1698`) | ✅ **100% Selesai** (Tasks `FE-1`–`FE-4`, commit `6cbc938`, 28/28 Vitest OK) |
| **Fase 2 — Institutional B2B (Sekolah & Bimbel)** | ✅ **100% Selesai** (Tasks `2.1`–`2.8`, commit `bd1aec1`, **117/117 test OK**) | ⏳ **Siap Dimulai**: Tasks `FE-2.1`, `FE-2.2`, `FE-2.3` |
| **Fase 3 — Corporate & Training** | ⏳ Belum dimulai | ⏳ Belum dimulai |
| **Fase 4 — Specialized Assessment** | ⏳ Belum dimulai | ⏳ Belum dimulai |

### Cara Melanjutkan di Sesi Berikutnya
1. Mulai langsung dari **Frontend Task FE-2.1** di `../giras-frontend` (*Fondasi Multi-Tenant UI, Switcher Organisasi, Manajemen Cabang/Anggota/Import CSV/Kelas & Dashboard Kuota Langganan B2B*).
2. Rencana implementasi FE-2.1 sudah siap (rangkuman detail di bagian bawah dokumen ini); minta persetujuan user terlebih dahulu sebelum mulai menulis kode sesuai `AGENTS.md`.
3. Setelah `FE-2.1` selesai, lanjut berurutan ke `FE-2.2` dan `FE-2.3` (masing-masing tulis rencana → tunggu persetujuan → implementasi → `npm run lint`, `npm run test`, `npm run build`).
4. Jangan melakukan `git push` kecuali diminta eksplisit oleh user.

---

## Keputusan Arsitektur yang Sudah Disepakati Pengguna

### Fase 1
1. `REFERENSI_GIRAS.md` berada di `docs/REFERENSI_GIRAS.md`; `AGENTS.md` tidak diubah.
2. Nilai enum `QuestionVersion.WorkflowStatus` di DB (`PENDING_REVIEW`, `RETIRED`) dipertahankan; alias `canonical_status` (`review`, `archived`) disediakan secara aditif.
3. Kepatuhan Bagian 14 wajib dijaga (0 klaim resmi/sertifikat/IQ/CAT BKN/SNPMB; setiap `Exam` & `TryoutPackage` memiliki `assessment_status` + `effective_disclaimer`).

### Fase 2 (Institutional B2B)
1. **Urutan**: Selesaikan Backend **Tasks 2.1–2.8** terlebih dahulu (✅ selesai), lalu lanjut Frontend **Tasks FE-2.1–FE-2.3**.
2. **Multi-Organization Membership**: 1 `User` dapat tergabung di lebih dari 1 organisasi via `OrganizationMember`, dengan konteks tenant eksplisit pada URL (`/api/organizations/<org_id>/...`).
3. **CSV Student Import**: Mendukung 2 mode dalam 1 file — menautkan akun yang sudah ada (tanpa mengubah password) **dan** auto-create akun baru (`must_change_password=True`, password acak sementara dikembalikan **sekali** di HTTP response dan tidak pernah dicatat plaintext di `AuditLog`).
4. **Bank Soal Global untuk Institusi**: Institusi berlangganan dapat membaca & memakai soal `PLATFORM_PUBLIC` berstatus `PUBLISHED` secara *read-only* di ujian internalnya, dikontrol oleh `SubscriptionPlan.can_use_platform_bank` (fallback `organization.settings['can_use_platform_bank']` jika belum memiliki record langganan).

---

## Ringkasan Arsitektur Backend (Django 6.1 + DRF 3.18 + MySQL 8.0)

- **`config`**: JWT auth (username/email + token blacklist), RBAC 4 role global (`Participant`, `Author`, `Reviewer`, `Admin`), rate throttling, OpenAPI 3 (`drf-spectacular`), server-side pagination (`config/pagination.py`), pluggable background tasks, Redis versioned cache (`config/cache_utils.py`), `RequestIDAndTimingMiddleware` (termasuk konteks IP untuk audit), WhiteNoise, serta `/api/health/` & `/api/health/ready/`.
- **`accounts`**: Registrasi publik & `ParticipantProfile` (`education_level`, `target_exam_category`, `must_change_password`, `allow_public_ranking`), verifikasi email, reset/ubah password (otomatis membersihkan `must_change_password`), penonaktifan & anonimisasi UU PDP, serta **Central `AuditLog`** (`accounts/audit.py`, sanitasi PII, endpoint read-only `GET /api/admin/audit-logs/`).
- **`organizations`** *(Baru — Fase 2)*: Fondasi multi-tenant (`Organization`, `OrganizationBranch`, `OrganizationMember` dengan 5 role `ORG_ADMIN`/`PRINCIPAL`/`TEACHER`/`PROCTOR`/`STUDENT`, `ClassGroup`, `ClassGroupMember`), RBAC scoped (`IsOrgMember`, `IsOrgStaff`, `IsOrgTeachingStaff`, `IsOrgReportingRole`, `IsOrgAdmin`), bulk CSV import anggota + template, serta security audit IDOR matrix & anti-N+1 tests (`organizations/test_security_hardening.py`).
- **`questions`**: Master taxonomy dinamis (`MarketCategory`, `EducationLevel`, `ExamType`, `AssessmentCategory`, `ExamPromptProfile`), 10 master data REST API (`/api/master/...`), bank soal berversi (`QuestionVersion` SSoT + `Question.code` unik + metadata 5.1), isolasi konten multi-tenant (`ContentVisibility`: `PLATFORM_PUBLIC`/`ORG_PRIVATE`/`ORG_SHARED` + `questions/org_views.py`), pelaporan soal bermasalah (`QuestionIssueReport`), upload gambar WebP, bulk import CSV/XLSX, review ber-rubrik, dan AI Question Generator (Gemini).
- **`exams`**: Manajemen ujian (`ExamVisibility`: `PUBLIC`/`ORG_ONLY`, `AssessmentStatus` Bagian 14, `access_token`), `AssessmentBlueprint` + REST API (`/api/exams/blueprints/...`), immutable `AssessmentRevision` (termasuk `penalty_per_wrong` & auto-section dari blueprint), `ExamSession` (reguler/susulan/remedial, `allow_late_join_minutes`, `target_class_groups`, `eligible_users`), leaderboard SQL terisolasi tenant + privasi `allow_public_ranking`, serta `exams/org_views.py`.
- **`attempts`**: CBT engine (single/multi/TKP option-score/short-answer/numerical/essay, `PENALTY` negative marking, ragu-ragu persisten `is_marked_for_review`, resume guard `409 Conflict`, FK `participant` + `organization` + `class_group`), heartbeat (`POST /api/attempts/<id>/heartbeat/`), **Live Proctor Monitor & Incident Controls** (`attempts/proctor_service.py` & `org_proctor_views.py`: `monitor`, `extend-time`, `force-submit`), **Antrean Koreksi Uraian Per Tenant** (`attempts/grading_service.py` & `org_grading_views.py`), **Laporan Akademik Institusi, Ranking Internal & Export CSV** (`attempts/org_reports_service.py` & `org_report_views.py`), diagnostik per mapel/topik/kompetensi (`attempts/diagnostics.py`), dan CTT lengkap (KR-20, Cronbach's Alpha, `discrimination_index`, `item_total_correlation`, `is_effective`).
- **`billing`**: Katalog paket B2C (`TryoutPackage`), `Voucher` + batch generator, `Order` (termasuk `REFUNDED` + `refund_order`), `ManualTransferProvider` & `MidtransSnapProvider`, Executive Analytics, serta **Monetisasi B2B** (`SubscriptionPlan`, `OrganizationSubscription`, `billing/subscription_service.py` untuk penegakan kuota seat/staf/ujian & `can_use_platform_bank`, serta `billing/subscription_views.py`).

---

## Ringkasan Endpoint API Utama

### Health, Docs, Auth, Audit & Taxonomy
```text
GET  /api/health/ | /api/health/ready/
GET  /api/schema/ | /api/docs/ | /api/redoc/
POST /api/auth/register/ | token/ | token/refresh/ | logout/
GET/PATCH /api/auth/me/                                    (termasuk must_change_password, allow_public_ranking)
POST /api/auth/verify-email/ | resend-verification/ | password-reset/ | password-reset/confirm/ | change-password/ | deactivate-account/
GET  /api/admin/audit-logs/                                Central AuditLog (Admin, paginated + filter)
GET  /api/catalog/taxonomy/                                Master taxonomy publik (cached)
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
GET  /api/billing/subscription-plans/                      Paket B2B publik aktif
GET/POST /api/billing/admin/subscription-plans/ (+ PATCH /<plan_id>/)
GET/POST /api/billing/admin/org-subscriptions/  (+ PATCH /<sub_id>/)
```

### Bank Soal, Ujian & Attempt Global (`/api/questions/`, `/api/exams/`, `/api/attempts/`)
```text
POST /api/questions/ | media/upload/ | import/ | ai-generation/
GET  /api/questions/import/template/ | metadata/ | versions/ | issues/
GET/POST /api/exams/ | /exams/<id>/leaderboard/ | /exams/<id>/revisions/ | /exams/<id>/sessions/ | /exams/blueprints/
GET  /api/attempts/dashboard-summary/ | /me/
POST /api/attempts/exams/<id>/start/
GET  /api/attempts/<id>/questions/ | /result/
PUT  /api/attempts/<id>/responses/ | POST /submit/ | POST /heartbeat/ | POST /proctoring-events/
```

### Portal Institusi Multi-Tenant (`/api/organizations/`)
```text
GET/POST /api/organizations/                               Daftar org user (Admin: semua org + create org)
GET/PATCH /api/organizations/<org_id>/
GET/POST /api/organizations/<org_id>/branches/             (+ PATCH/DELETE /<branch_id>/)
GET/POST /api/organizations/<org_id>/members/              (+ PATCH/DELETE /<member_id>/)
GET/POST /api/organizations/<org_id>/members/import-template/ | /members/import/
GET/POST /api/organizations/<org_id>/classes/              (+ PATCH/DELETE /<class_id>/ & /<class_id>/members/)
GET/POST /api/organizations/<org_id>/question-banks/ | stimuli/ | questions/ | questions/import/
GET/POST /api/organizations/<org_id>/exams/ | /exams/<id>/revisions/ | /exams/<id>/sessions/ | /my-sessions/
GET  /api/organizations/<org_id>/sessions/<session_id>/monitor/
POST /api/organizations/<org_id>/attempts/<attempt_id>/extend-time/ | force-submit/
GET  /api/organizations/<org_id>/grading-queue/ | /sessions/<session_id>/grading-queue/
POST /api/organizations/<org_id>/attempts/<attempt_id>/responses/<response_id>/grade/
GET  /api/organizations/<org_id>/reports/overview/ | ranking/ | students/<user_id>/
GET  /api/organizations/<org_id>/sessions/<session_id>/export-csv/
GET  /api/organizations/<org_id>/subscription/
```

---

## Rencana Ringkas Frontend Fase 2 (`../giras-frontend`) — Menunggu Eksekusi

| Task | Status | Ruang Lingkup Utama |
| --- | :---: | --- |
| **FE-2.1** | ⏳ **Berikutnya** *(Plan siap, tunggu persetujuan)* | Sinkronisasi `must_change_password` (banner di `AppLayout` + refresh `/me` saat ubah password) & toggle `allow_public_ranking` di `ProfilePage`; domain `src/domains/organization/` (types, API client, `orgContextStore`, hooks); `OrgSwitcher` di `AppSidebar`; halaman `/org/:orgId/manage` (profil, cabang, anggota + dialog CSV import dry-run/commit dengan *one-time* `temporary_password`, kelas + anggota kelas), `/org/:orgId/subscription` (status paket, progress kuota, warning >=80%/expired, riwayat), dan `/staff/organizations` (Admin B2B: orgs, `SubscriptionPlan`, `OrganizationSubscription` + override); +3 Vitest suites. |
| **FE-2.2** | ⏳ Menunggu | Portal Bank Soal Organisasi (+ toggle baca bank global `include_platform`), Manajemen Ujian `ORG_ONLY` & Sesi Kelas/Susulan/Remedial (`/org/:orgId/exams`), halaman jadwal sesi siswa (`/org/:orgId/my-sessions`), Live Proctor Console (`/org/:orgId/sessions/:sessionId/monitor` + dialog `extend-time` & `force-submit`), dan integrasi heartbeat `POST /api/attempts/:id/heartbeat/` di `ExamAttemptPage`. |
| **FE-2.3** | ⏳ Menunggu | Antrean Koreksi Uraian (`ESSAY`) per organisasi/sesi (`/org/:orgId/grading`), Dashboard Laporan Akademik Institusi (`/org/:orgId/reports`: overview kelas/cabang/mapel/topik/kompetensi, ranking internal dengan indikator anonim, detail progres per siswa, dan tombol export CSV nilai sesi), plus update `docs/GAP_ANALYSIS.md` menandai Fase 2 100% selesai. |

---

## Perintah Verifikasi Cepat

### Backend (`giras-backend`)
```bash
myvenv/bin/ruff check .
myvenv/bin/python manage.py check
myvenv/bin/python manage.py makemigrations --check --dry-run
myvenv/bin/python manage.py spectacular --validate --file /dev/null
myvenv/bin/python manage.py test --noinput   # 117/117 OK
```

### Frontend (`../giras-frontend`)
```bash
npm run lint    # ESLint 0 error
npm run test    # Vitest (saat ini 10/10 file, 28/28 tests OK)
npm run build   # tsc -b && vite build
```
