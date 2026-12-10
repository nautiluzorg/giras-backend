# SOP Penanganan Insiden Ujian & Pemulihan Operasional — GIRAS Tryout Center

Dokumen ini merupakan prosedur operasional standar (SOP) untuk menangani insiden selama pelaksanaan ujian/tryout serta uji pemulihan (*backup & restore*), mengacu pada `docs/REFERENSI_GIRAS.md` Bagian 11 (*Tata Kelola, Privasi, dan Keamanan*) dan Bagian 12 (*Integrasi dan Skalabilitas Teknis*).

---

## 1. Klasifikasi Tingkat Keparahan (Severity)

| Tingkat | Contoh Insiden | Target Respons Awal | Eskalasi |
| :---: | --- | :---: | --- |
| **SEV-1 (Kritis)** | API down saat Tryout Akbar serentak, database tidak dapat diakses, kebocoran kunci jawaban/token | ≤ 5 menit | On-call Backend Engineer + Admin Platform |
| **SEV-2 (Tinggi)** | Soal pada revisi `PUBLISHED` memiliki kunci keliru/gambar rusak, sesi ujian terkunci massal, webhook pembayaran gagal massal | ≤ 15 menit | Reviewer/Tim Konten + Admin Platform |
| **SEV-3 (Menengah)** | Peserta tunggal putus jaringan/browser crash, permintaan refund manual, peninjauan flag proctoring | ≤ 60 menit | Tim Support + Admin Operasional |

---

## 2. Prosedur Insiden Saat Ujian Berlangsung

### 2.1 Peserta Putus Koneksi, Refresh, atau Ganti Perangkat
- Jawaban dan tanda ragu-ragu (`is_marked_for_review`) tersimpan secara persisten di server setiap autosave (`PUT /api/attempts/{attempt_id}/responses/`).
- Untuk melanjutkan attempt `IN_PROGRESS` tanpa membuat attempt duplikat (dan tetap bekerja meski `max_attempts=1`), frontend/operator memanggil:
  - `POST /api/attempts/exams/{exam_id}/start/` dengan payload `{"resume_if_active": true}` → mengembalikan `200 OK` beserta attempt aktif yang sama dan `remaining_seconds` terbaru.
  - Lalu muat ulang soal dan jawaban tersimpan lewat `GET /api/attempts/{attempt_id}/questions/`.
- Jika waktu habis (`expires_at` terlewati), server otomatis memfinalisasi attempt ke `EXPIRED` dan menghitung skor berdasarkan seluruh jawaban yang sudah tersimpan (`sync_attempt_expiration`).

### 2.2 Kendala Sesi Ujian & Token Akses (`ExamSession`)
- Verifikasi status sesi (`GET /api/exams/{exam_id}/sessions/`): pastikan `session_status=OPEN`, waktu saat ini berada dalam rentang `starts_at..ends_at`, dan `max_participants` belum penuh.
- Jika perlu membuka ulang sesi, memperpanjang `ends_at`, atau merotasi `access_token`, Admin menjalankan `PATCH /api/exams/sessions/{session_id}/`.
- Token ujian (`Exam.access_token`) bersifat `write_only` di API publik peserta dan tidak pernah dibocorkan pada `GET /api/exams/`.

### 2.3 Temuan Soal Bermasalah pada Paket Aktif
1. Peserta (setelah submit/expired) atau staf internal melaporkan masalah via `POST /api/questions/issues/` (`TYPO`, `WRONG_KEY`, `AMBIGUOUS`, `EXPLANATION_ERROR`, `MEDIA_BROKEN`, `SOURCE_COPYRIGHT`).
2. Reviewer/Admin meninjau antrean `GET /api/questions/issues/?in_active_revision=true` untuk memprioritaskan soal yang sedang dipakai pada `AssessmentRevision` berstatus `PUBLISHED`.
3. Saat masalah terkonfirmasi, Reviewer/Admin menindaklanjuti via `PATCH /api/questions/issues/{report_id}/` dengan `{"report_status": "RESOLVED", "retire_version": true, "resolution_notes": "..."}`:
   - `QuestionVersion` otomatis ditarik ke status `RETIRED` (tidak akan dipilih lagi untuk revisi baru).
   - **Snapshot pada revisi yang sudah dipublikasikan tetap immutable** agar hasil peserta terdahulu tetap dapat diaudit.
4. Untuk peserta baru, Admin menerbitkan revisi pengganti (`POST /api/exams/{exam_id}/revisions/` → `POST /api/exams/revisions/{id}/publish/`) dengan versi soal yang telah diperbaiki.
5. Jika diperlukan koreksi nilai manual bagi peserta yang sudah submit, Reviewer/Admin menggunakan `POST /api/attempts/{attempt_id}/responses/{response_id}/grade/` (seluruh perubahan nilai tercatat otomatis di `AuditLog` dengan `action=GRADE_UPDATED`).

### 2.4 Pelanggaran Proctoring & Sesi Ganda
- Pantau ringkasan integritas ujian via `GET /api/attempts/exams/{exam_id}/proctoring-summary/`.
- Keputusan diskualifikasi atau tindak lanjut akademik harus selalu ditinjau manusia (*human-in-the-loop*), mengacu pada bukti `AttemptProctoringEvent` dan `AuditLog`.

### 2.5 Pembatalan & Pengembalian Dana (`Refund`)
- Untuk order `PAID` yang disetujui pengembalian dananya, Admin menjalankan `POST /api/billing/orders/{invoice_number}/refund/` dengan `admin_note` yang jelas.
- Sistem mengubah status order menjadi `REFUNDED`, mencabut `ExamEnrollment` secara aman (hanya untuk ujian yang tidak lagi tercakup oleh order `PAID` lain milik peserta tersebut), dan mencatat `AuditLog(action=ORDER_REFUNDED)`.

---

## 3. Investigasi & Audit Trail

- Seluruh aksi sensitif (manual grading, approval/cancel/refund order, CRUD paket/voucher/ujian, publikasi revisi, perubahan role, penonaktifan akun UU PDP) tercatat di `GET /api/admin/audit-logs/` (khusus `Admin`, *read-only*) lengkap dengan `actor`, `before_data`, `after_data`, `ip_address`, dan korelasi `X-Request-ID`.
- Gunakan header respons `X-Request-ID` untuk melacak log aplikasi secara cepat saat terjadi error atau latensi tinggi.

---

## 4. Prosedur Backup & Uji Restore Berkala

### 4.1 Backup Harian Otomatis
Jalankan `scripts/backup_mysql.sh` melalui cron harian (retensi default 14 hari):
```bash
DB_HOST=127.0.0.1 DB_PORT=3306 DB_NAME=giras_db DB_USER=giras DB_PASSWORD=*** \
  BACKUP_DIR=/var/backups/giras ./scripts/backup_mysql.sh
```

### 4.2 Uji Restore Berkala (Minimal 1× per Bulan & Sebelum Tryout Akbar)
Jalankan `scripts/test_restore_mysql.sh` untuk memverifikasi dump dapat di-restore secara penuh ke database sementara terisolasi tanpa menyentuh database produksi:
```bash
DB_HOST=127.0.0.1 DB_PORT=3306 DB_NAME=giras_db DB_USER=giras DB_PASSWORD=*** \
  BACKUP_DIR=/var/backups/giras ./scripts/test_restore_mysql.sh
```
Skrip akan:
1. Memvalidasi integritas arsip gzip (`gzip -t`),
2. Membuat database uji terisolasi `${DB_NAME}_restore_verify_<timestamp>`,
3. Merestore dump dan memverifikasi tabel inti beserta jumlah barisnya,
4. Menghapus database uji otomatis saat selesai (`trap cleanup EXIT`).
