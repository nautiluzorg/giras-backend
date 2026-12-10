# Aturan Project Giras Tryout Center

## Sumber kebenaran
- Arah produk, katalog ujian, skema data, dan roadmap ada di `docs/REFERENSI_GIRAS.md`.
- Baca dokumen itu sebelum mengerjakan task besar (fitur baru, perubahan skema database, perubahan alur ujian).
- Jika ada konflik antara kode saat ini dan dokumen referensi, jangan langsung mengubah kode. Laporkan konfliknya dan minta keputusan.

## Prinsip produk
- Giras adalah Digital Assessment & CBT Platform untuk B2C dan B2B: satu core assessment engine yang reusable, dengan katalog ujian yang modular.
- Prioritas pengembangan mengikuti roadmap Fase 1-4 di referensi (Bagian 9). Kerjakan Fase 1 lebih dulu kecuali diminta lain.

## Aturan teknis
- Jangan hard-code daftar mata pelajaran, jenjang, kategori ujian, atau istilah STS/SAS/TKA. Semua harus configurable lewat master data di database.
- Pisahkan entitas: market category, education level, exam category, exam type, subject/competency, topic, question bank, exam package, exam session, attempt/result.
- Soal wajib punya metadata: kode unik, versi, tipe, tingkat kesulitan, kunci, pembahasan, sumber, status (draft, review, approved, published, archived).
- Terapkan role-based access control dan isolasi data antar organisasi/tenant untuk fitur B2B.
- Autosave dan pemulihan attempt harus dijaga agar jawaban peserta tidak hilang.
- Catat audit log untuk perubahan soal, perubahan nilai, dan tindakan sensitif admin.
- Perubahan skema harus lewat migration yang aman untuk data lama (tidak ada data loss) dan menyertakan cara rollback.
- Ikuti gaya kode, struktur folder, dan konvensi yang sudah ada. Jangan mengganti stack.

## Aturan konten dan klaim (Bagian 14 referensi)
- Jangan mengklaim paket sebagai ujian resmi, sertifikasi resmi, atau jaminan lulus. Gunakan label: simulasi, persiapan, atau prediksi.
- TOEFL, TOEIC, IELTS, JLPT, TOPIK, HSK dan sejenisnya: wajib berlabel "preparation/prediksi".
- Jangan menyebut hasil latihan penalaran sebagai skor IQ klinis. Tes psikologi/kepribadian bersifat non-diagnostik.
- SNBP bukan ujian CBT: hanya alat bantu pemetaan kesiapan, bukan simulasi ujian.
- TKA, ujian sekolah, dan AKM adalah hal berbeda: jangan dipertukarkan.
- Tes fisik, kesehatan, wawancara, dan praktik tidak digantikan oleh CBT.
- Setiap paket punya atribut status: resmi/berdasarkan regulasi, simulasi persiapan, ujian internal institusi, atau asesmen buatan organisasi.

## Cara bekerja
- Untuk task besar: tulis rencana dulu, tunggu persetujuan, lalu implementasi per tahap kecil.
- Satu task per sesi. Jangan menyentuh modul di luar ruang lingkup task.
- Jangan menghapus atau menulis ulang fitur yang sudah berjalan tanpa alasan jelas.
- Setelah selesai: jalankan build, test, dan lint, lalu ringkas perubahan, hasil test, dan hal yang masih perlu diputuskan.
