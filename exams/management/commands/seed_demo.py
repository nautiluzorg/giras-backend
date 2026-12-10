from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction

from billing.models import TryoutPackage, Voucher
from config.permissions import (
    ROLE_ADMIN,
    ROLE_AUTHOR,
    ROLE_PARTICIPANT,
    ROLE_REVIEWER,
    assign_role,
    ensure_default_roles,
)
from exams.models import (
    AssessmentRevision,
    AssessmentSectionSnapshot,
    AssessmentStatus,
    Exam,
)
from exams.services import create_draft_revision, publish_assessment_revision
from questions.models import (
    AssessmentCategory,
    EducationLevel,
    ExamPromptProfile,
    ExamType,
    MarketCategory,
    Question,
    QuestionBank,
    QuestionBankItem,
    QuestionStimulus,
    QuestionVersion,
    QuestionVersionOption,
    Subject,
    Topic,
)

User = get_user_model()

DEMO_USERS = [
    ('admin_demo', 'admin@giras.local', ROLE_ADMIN, True),
    ('author_demo', 'author@giras.local', ROLE_AUTHOR, False),
    ('reviewer_demo', 'reviewer@giras.local', ROLE_REVIEWER, False),
    ('peserta_demo', 'peserta@giras.local', ROLE_PARTICIPANT, False),
]

DEMO_MARKET_CATEGORIES = [
    ('EDUCATION', 'Pendidikan (Sekolah & Perguruan Tinggi)', 1),
    ('GOVERNMENT_SELECTION', 'Seleksi Instansi Pemerintah (ASN & Kedinasan)', 2),
    ('CORPORATE', 'Korporasi & Rekrutmen (HRD / L&D)', 3),
    ('PUBLIC_PROFESSIONAL', 'Publik, Bahasa & Kompetensi Profesional', 4),
]

DEMO_EDUCATION_LEVELS = [
    ('SD', 'SD / MI', 'EDUCATION', 1),
    ('SMP', 'SMP / MTs', 'EDUCATION', 2),
    ('SMA_SMK', 'SMA / MA / SMK', 'EDUCATION', 3),
    ('MAHASISWA', 'Mahasiswa / Perguruan Tinggi', 'EDUCATION', 4),
    ('UMUM', 'Umum / Pelamar Seleksi', 'GOVERNMENT_SELECTION', 5),
]

DEMO_EXAM_TYPES = [
    ('TRYOUT', 'Tryout / Simulasi', 1),
    ('DIAGNOSTIC', 'Tes Diagnostik', 2),
    ('INTERNAL_EXAM', 'Ujian Internal Institusi', 3),
    ('PRE_TEST', 'Pre-Test', 4),
    ('POST_TEST', 'Post-Test', 5),
    ('REMEDIAL', 'Remedial', 6),
    ('PLACEMENT', 'Tes Penempatan', 7),
]

DEMO_CATEGORIES = [
    ('CPNS', 'CPNS (SKD & SKB)', 'GOVERNMENT_SELECTION', ['UMUM'], 1),
    ('PPPK', 'PPPK', 'GOVERNMENT_SELECTION', ['UMUM'], 2),
    ('UTBK', 'UTBK-SNBT', 'EDUCATION', ['SMA_SMK', 'MAHASISWA'], 3),
    ('KEDINASAN', 'Sekolah Kedinasan', 'GOVERNMENT_SELECTION', ['SMA_SMK', 'UMUM'], 4),
    ('TKA', 'Tes Kemampuan Akademik (TKA)', 'EDUCATION', ['SD', 'SMP', 'SMA_SMK'], 5),
    ('UJIAN_SEKOLAH', 'Ujian Sekolah / Asesmen Internal', 'EDUCATION', ['SD', 'SMP', 'SMA_SMK'], 6),
]

DEMO_PROMPT_PROFILES = [
    (
        'CPNS_TWK',
        'Persiapan SKD CPNS — TWK',
        'CPNS',
        'UMUM',
        5,
        False,
        False,
        1,
        'Persiapan SKD CPNS - Tes Wawasan Kebangsaan (TWK): fokus pada penalaran kontekstual '
        '(HOTS) seputar Nasionalisme, Integritas, Bela Negara, Pilar Negara, dan Bahasa Negara.',
    ),
    (
        'CPNS_TIU',
        'Persiapan SKD CPNS — TIU',
        'CPNS',
        'UMUM',
        5,
        False,
        True,
        2,
        'Persiapan SKD CPNS - Tes Intelegensia Umum (TIU): fokus pada kemampuan verbal, numerik, '
        'dan logika deduktif dengan tepat 1 kunci jawaban pasti.',
    ),
    (
        'CPNS_TKP',
        'Persiapan SKD CPNS — TKP (Skor 1–5)',
        'CPNS',
        'UMUM',
        5,
        True,
        False,
        3,
        'Persiapan SKD CPNS - Tes Karakteristik Pribadi (TKP): sajikan studi kasus situasi kerja '
        'dengan 5 opsi realistis/positif bergradasi skor 5, 4, 3, 2, dan 1.',
    ),
    (
        'PPPK_MANAJERIAL',
        'Persiapan PPPK — Kompetensi Manajerial & Sosial Kultural',
        'PPPK',
        'UMUM',
        4,
        False,
        False,
        4,
        'Persiapan Seleksi Kompetensi PPPK: sajikan studi kasus perencanaan, koordinasi, '
        'kepemimpinan, dan interaksi sosial keberagaman di lingkungan kerja.',
    ),
    (
        'UTBK_SNBT',
        'Persiapan UTBK-SNBT',
        'UTBK',
        'SMA_SMK',
        5,
        False,
        True,
        5,
        'Persiapan UTBK-SNBT: penalaran kognitif tingkat tinggi (HOTS), literasi berbasis konteks '
        'nyata, dan distraktor akademik yang masuk akal.',
    ),
    (
        'KEDINASAN',
        'Persiapan Sekolah Kedinasan',
        'KEDINASAN',
        'SMA_SMK',
        5,
        False,
        True,
        6,
        'Persiapan seleksi sekolah kedinasan: soal akademik dan penalaran ketat dengan pembahasan '
        'langkah demi langkah.',
    ),
    (
        'TKA_SMA',
        'Persiapan TKA — SMA/MA/SMK',
        'TKA',
        'SMA_SMK',
        5,
        False,
        True,
        7,
        'Persiapan Tes Kemampuan Akademik (TKA) jenjang SMA/MA/SMK: fokus pada penguasaan konsep '
        'akademik dan penalaran lintas topik sesuai mata pelajaran pilihan/wajib periode berlaku.',
    ),
    (
        'UJIAN_SEKOLAH_SMP',
        'Ujian Sekolah — SMP/MTs',
        'UJIAN_SEKOLAH',
        'SMP',
        4,
        False,
        True,
        8,
        'Evaluasi internal / Ujian Sekolah jenjang SMP/MTs: pemahaman konsep, literasi numerasi, '
        'dan pemecahan masalah bertahap.',
    ),
    (
        'UJIAN_SEKOLAH_SD',
        'Ujian Sekolah — SD/MI',
        'UJIAN_SEKOLAH',
        'SD',
        4,
        False,
        False,
        9,
        'Evaluasi internal / Ujian Sekolah jenjang SD/MI: bahasa komunikatif, ramah anak, '
        'dan kontekstual kehidupan sehari-hari.',
    ),
]

DEMO_EXAM_TITLE = 'Tryout Demo GIRAS 2026'
CPNS_EXAM_TITLE = 'Tryout SKD CPNS 2026 (TWK • TIU • TKP)'
UTBK_EXAM_TITLE = 'Tryout UTBK-SNBT 2026 (Literasi & Penalaran)'

LEGACY_CPNS_PACKAGE_SUBTITLE = (
    'Simulasi CAT BKN lengkap dengan bobot TKP 1-5 & passing grade subtest'
)
COMPLIANT_CPNS_PACKAGE_SUBTITLE = (
    'Simulasi persiapan CAT SKD CPNS dengan bobot TKP 1-5 & evaluasi ambang batas subtest'
)
CPNS_SIMULATION_DISCLAIMER = (
    'Simulasi persiapan mandiri SKD CPNS oleh GIRAS (bukan ujian resmi BKN '
    'dan bukan jaminan kelulusan seleksi ASN).'
)
UTBK_SIMULATION_DISCLAIMER = (
    'Simulasi persiapan mandiri UTBK-SNBT oleh GIRAS (bukan ujian resmi SNPMB '
    'dan bukan jaminan kelulusan seleksi PTN).'
)


def _get_or_create_published_version(
    *,
    text,
    qtype,
    difficulty,
    explanation,
    options,
    category,
    education_level=None,
    subject,
    topic,
    bank,
    author,
    order=1,
    stimulus=None,
    expected_answer_text='',
    numerical_tolerance=None,
):
    question = Question.objects.filter(exam__isnull=True, question_text=text).first()
    if question is None:
        question = Question.objects.create(
            exam=None,
            question_text=text,
            order=order,
            question_type=qtype,
            difficulty=difficulty,
            explanation=explanation,
            category=category,
            education_level=education_level,
            subject=subject,
            topic=topic,
            author=author,
        )
    QuestionBankItem.objects.get_or_create(
        bank=bank,
        question=question,
        defaults={'added_by': author},
    )
    version = question.versions.filter(version_number=1).first()
    if version is None:
        version = QuestionVersion.objects.create(
            question=question,
            version_number=1,
            workflow_status=QuestionVersion.WorkflowStatus.PUBLISHED,
            question_text=text,
            stimulus=stimulus,
            explanation=explanation,
            expected_answer_text=expected_answer_text,
            numerical_tolerance=numerical_tolerance,
            question_type=qtype,
            difficulty=difficulty,
            category=category,
            education_level=education_level,
            subject=subject,
            topic=topic,
            author=author,
        )
        QuestionVersionOption.objects.bulk_create([
            QuestionVersionOption(
                version=version,
                option_text=opt['text'],
                order=opt_order,
                is_correct=opt.get('is_correct', False),
                option_score=opt.get('option_score'),
            )
            for opt_order, opt in enumerate(options, start=1)
        ])
    return version


class Command(BaseCommand):
    help = 'Seed idempotent local demo users, categories, SKD CPNS, UTBK-SNBT, and General demo exams.'

    @transaction.atomic
    def handle(self, *args, **options):
        ensure_default_roles()

        users_by_name = {}
        for username, email, role, is_staff in DEMO_USERS:
            user, created = User.objects.get_or_create(
                username=username,
                defaults={'email': email, 'is_staff': is_staff},
            )
            if created:
                user.set_password('password123')
                user.save(update_fields=['password'])
            assign_role(user, role)
            users_by_name[username] = user

        author = users_by_name['author_demo']
        admin = users_by_name['admin_demo']

        market_categories = {}
        for code, name, order in DEMO_MARKET_CATEGORIES:
            mc, _ = MarketCategory.objects.get_or_create(
                code=code,
                defaults={'name': name, 'display_order': order},
            )
            market_categories[code] = mc

        education_levels = {}
        for code, name, market_code, order in DEMO_EDUCATION_LEVELS:
            lvl, _ = EducationLevel.objects.get_or_create(
                code=code,
                defaults={
                    'name': name,
                    'market_category': market_categories[market_code],
                    'display_order': order,
                },
            )
            education_levels[code] = lvl

        exam_types = {}
        for code, name, order in DEMO_EXAM_TYPES:
            et, _ = ExamType.objects.get_or_create(
                code=code,
                defaults={'name': name, 'display_order': order},
            )
            exam_types[code] = et

        categories = {}
        for code, name, market_code, level_codes, order in DEMO_CATEGORIES:
            cat, _ = AssessmentCategory.objects.get_or_create(
                code=code,
                defaults={
                    'name': name,
                    'market_category': market_categories[market_code],
                    'display_order': order,
                },
            )
            if cat.market_category_id is None:
                cat.market_category = market_categories[market_code]
                cat.display_order = order
                cat.save(update_fields=['market_category', 'display_order', 'updated_at'])
            cat.education_levels.add(*(education_levels[lc] for lc in level_codes))
            categories[code] = cat

        for (
            p_code,
            p_name,
            p_cat_code,
            p_lvl_code,
            p_opt_count,
            p_weighted,
            p_katex,
            p_order,
            p_guideline,
        ) in DEMO_PROMPT_PROFILES:
            ExamPromptProfile.objects.get_or_create(
                code=p_code,
                defaults={
                    'name': p_name,
                    'exam_category': categories[p_cat_code],
                    'education_level': education_levels[p_lvl_code],
                    'default_option_count': p_opt_count,
                    'default_weighted_scoring': p_weighted,
                    'default_use_katex': p_katex,
                    'display_order': p_order,
                    'guideline': p_guideline,
                },
            )

        subject, _ = Subject.objects.get_or_create(
            code='DEMO-MAT',
            defaults={'name': 'Matematika & Penalaran'},
        )
        subject.categories.add(
            categories['CPNS'],
            categories['UTBK'],
            categories['TKA'],
            categories['UJIAN_SEKOLAH'],
        )
        subject.education_levels.add(
            education_levels['SMP'],
            education_levels['SMA_SMK'],
            education_levels['UMUM'],
        )
        topic, _ = Topic.objects.get_or_create(
            subject=subject,
            code='DEMO-ALG',
            defaults={'name': 'Aljabar, Literasi & Statistika'},
        )
        bank, _ = QuestionBank.objects.get_or_create(
            code='DEMO-BANK',
            defaults={'name': 'Bank Soal Demo GIRAS', 'owner': author},
        )

        # 1. General Demo Exam (keeps existing 3-item structure)
        v_sc = _get_or_create_published_version(
            text='Jika 3x + 6 = 21, berapakah nilai x?',
            qtype=Question.QuestionType.SINGLE_CHOICE,
            difficulty=Question.Difficulty.EASY,
            explanation='3x = 21 - 6 = 15, sehingga x = 15 / 3 = 5.',
            options=[
                {'text': '3', 'is_correct': False},
                {'text': '5', 'is_correct': True},
                {'text': '7', 'is_correct': False},
                {'text': '9', 'is_correct': False},
            ],
            category=categories['UJIAN_SEKOLAH'],
            education_level=education_levels['SMA_SMK'],
            subject=subject,
            topic=topic,
            bank=bank,
            author=author,
            order=1,
        )
        v_mc = _get_or_create_published_version(
            text='Pilih semua bilangan prima dari daftar berikut:',
            qtype=Question.QuestionType.MULTIPLE_CHOICE,
            difficulty=Question.Difficulty.MEDIUM,
            explanation='Bilangan prima adalah bilangan > 1 yang hanya habis dibagi 1 dan dirinya sendiri: 2, 5, dan 7.',
            options=[
                {'text': '2', 'is_correct': True},
                {'text': '5', 'is_correct': True},
                {'text': '7', 'is_correct': True},
                {'text': '9', 'is_correct': False},
            ],
            category=categories['UJIAN_SEKOLAH'],
            education_level=education_levels['SMP'],
            subject=subject,
            topic=topic,
            bank=bank,
            author=author,
            order=2,
        )
        v_essay = _get_or_create_published_version(
            text='Jelaskan secara singkat perbedaan antara rata-rata (mean) dan median dalam statistika.',
            qtype=Question.QuestionType.ESSAY,
            difficulty=Question.Difficulty.MEDIUM,
            explanation='Mean adalah jumlah seluruh nilai dibagi banyaknya data; median adalah nilai tengah setelah data diurutkan.',
            options=[],
            category=categories['UJIAN_SEKOLAH'],
            education_level=education_levels['SMA_SMK'],
            subject=subject,
            topic=topic,
            bank=bank,
            author=author,
            order=3,
        )

        demo_exam, _ = Exam.objects.get_or_create(
            title=DEMO_EXAM_TITLE,
            defaults={
                'description': 'Paket demo campuran pilihan ganda, kompleks, dan esai.',
                'category': categories['UJIAN_SEKOLAH'],
                'market_category': market_categories['EDUCATION'],
                'education_level': education_levels['SMA_SMK'],
                'exam_type': exam_types['DIAGNOSTIC'],
                'duration': 30,
                'is_active': True,
                'is_free': True,
                'assessment_status': AssessmentStatus.PREPARATION_SIMULATION,
            },
        )
        if not demo_exam.revisions.filter(status=AssessmentRevision.Status.PUBLISHED).exists():
            publish_assessment_revision(
                create_draft_revision(demo_exam, created_by=admin),
                item_specs=[
                    {'question_version': v_sc, 'weight': Decimal('3.000'), 'scoring_rule': 'SINGLE_CORRECT'},
                    {'question_version': v_mc, 'weight': Decimal('4.000'), 'scoring_rule': 'MULTI_SELECT_PARTIAL'},
                    {'question_version': v_essay, 'weight': Decimal('3.000'), 'scoring_rule': 'MANUAL'},
                ],
            )

        # 2. SKD CPNS 2026 Exam (TWK + TIU + TKP with option scores 1-5 & passing grades!)
        v_twk = _get_or_create_published_version(
            text='Semboyan Bhinneka Tunggal Ika berasal dari kitab Sutasoma karangan...',
            qtype=Question.QuestionType.SINGLE_CHOICE,
            difficulty=Question.Difficulty.EASY,
            explanation='Kitab Sutasoma dikarang oleh Mpu Tantular pada masa Kerajaan Majapahit.',
            options=[
                {'text': 'Mpu Prapanca', 'is_correct': False},
                {'text': 'Mpu Tantular', 'is_correct': True},
                {'text': 'Mpu Sedah', 'is_correct': False},
                {'text': 'Mpu Panuluh', 'is_correct': False},
            ],
            category=categories['CPNS'],
            subject=subject,
            topic=topic,
            bank=bank,
            author=author,
            order=4,
        )
        v_tiu = _get_or_create_published_version(
            text='Deret angka: 2, 6, 12, 20, 30, ... Bilangan selanjutnya adalah:',
            qtype=Question.QuestionType.SINGLE_CHOICE,
            difficulty=Question.Difficulty.MEDIUM,
            explanation='Selisih bertingkat: +4, +6, +8, +10, maka berikutnya +12 sehingga 30 + 12 = 42.',
            options=[
                {'text': '40', 'is_correct': False},
                {'text': '42', 'is_correct': True},
                {'text': '44', 'is_correct': False},
                {'text': '46', 'is_correct': False},
            ],
            category=categories['CPNS'],
            subject=subject,
            topic=topic,
            bank=bank,
            author=author,
            order=5,
        )
        v_tkp = _get_or_create_published_version(
            text='Saat jam layanan publik hampir tutup, seorang warga lansia datang dengan berkas yang kurang lengkap. Sikap Anda adalah...',
            qtype=Question.QuestionType.SINGLE_CHOICE,
            difficulty=Question.Difficulty.MEDIUM,
            explanation='Pelayanan publik prima (poin 5) mengutamakan empati, solusi konkret, dan tetap patuh pada prosedur.',
            options=[
                {
                    'text': 'Menyambut dengan ramah, menjelaskan kekurangan berkas dengan jelas, dan membantu menyiapkan daftar syarat untuk kunjungan besok.',
                    'is_correct': True,
                    'option_score': Decimal('5.000'),
                },
                {
                    'text': 'Menerima berkas sementara dan meminta warga melengkapinya keesokan hari.',
                    'is_correct': False,
                    'option_score': Decimal('4.000'),
                },
                {
                    'text': 'Menyarankan warga datang lagi besok pagi dengan berkas lengkap.',
                    'is_correct': False,
                    'option_score': Decimal('3.000'),
                },
                {
                    'text': 'Menyerahkan ke rekan kerja lain karena jam kerja hampir selesai.',
                    'is_correct': False,
                    'option_score': Decimal('2.000'),
                },
                {
                    'text': 'Menolak melayani karena loket sudah hampir tutup.',
                    'is_correct': False,
                    'option_score': Decimal('1.000'),
                },
            ],
            category=categories['CPNS'],
            subject=subject,
            topic=topic,
            bank=bank,
            author=author,
            order=6,
        )

        cpns_exam, _ = Exam.objects.get_or_create(
            title=CPNS_EXAM_TITLE,
            defaults={
                'description': 'Simulasi persiapan CAT SKD CPNS dengan subtest TWK, TIU, TKP (bobot opsi 1-5) dan evaluasi ambang batas per subtest.',
                'category': categories['CPNS'],
                'market_category': market_categories['GOVERNMENT_SELECTION'],
                'education_level': education_levels['UMUM'],
                'exam_type': exam_types['TRYOUT'],
                'duration': 45,
                'is_active': True,
                'is_free': True,
                'assessment_status': AssessmentStatus.PREPARATION_SIMULATION,
                'disclaimer_text': CPNS_SIMULATION_DISCLAIMER,
            },
        )
        if not cpns_exam.revisions.filter(status=AssessmentRevision.Status.PUBLISHED).exists():
            publish_assessment_revision(
                create_draft_revision(cpns_exam, created_by=admin),
                section_specs=[
                    {
                        'code': 'TWK',
                        'name': 'Tes Wawasan Kebangsaan',
                        'passing_score': Decimal('5.000'),
                        'scoring_method': AssessmentSectionSnapshot.ScoringMethod.STANDARD,
                    },
                    {
                        'code': 'TIU',
                        'name': 'Tes Intelegensi Umum',
                        'passing_score': Decimal('5.000'),
                        'scoring_method': AssessmentSectionSnapshot.ScoringMethod.STANDARD,
                    },
                    {
                        'code': 'TKP',
                        'name': 'Tes Karakteristik Pribadi',
                        'passing_score': Decimal('4.000'),
                        'scoring_method': AssessmentSectionSnapshot.ScoringMethod.OPTION_SCORE,
                    },
                ],
                item_specs=[
                    {'question_version': v_twk, 'weight': Decimal('5.000'), 'section_code': 'TWK'},
                    {'question_version': v_tiu, 'weight': Decimal('5.000'), 'section_code': 'TIU'},
                    {'question_version': v_tkp, 'weight': Decimal('5.000'), 'section_code': 'TKP'},
                ],
            )

        # 3. UTBK-SNBT 2026 Exam (Shared Stimulus Passage + Numerical auto-grade)
        stimulus, _ = QuestionStimulus.objects.get_or_create(
            title='Wacana Literasi Energi Terbarukan Indonesia',
            defaults={
                'content': (
                    'Pada tahun 2025, kapasitas pembangkit listrik tenaga surya (PLTS) di sebuah provinsi '
                    'meningkat dari 120 MW menjadi 150 MW. Pemerintah daerah menargetkan pertumbuhan linear '
                    'sebesar 30 MW setiap tahun untuk mempercepat transisi energi bersih.'
                ),
                'created_by': author,
            },
        )
        v_utbk_lit = _get_or_create_published_version(
            text='Berdasarkan wacana di atas, berapakah persentase peningkatan kapasitas PLTS pada tahun 2025?',
            qtype=Question.QuestionType.SINGLE_CHOICE,
            difficulty=Question.Difficulty.MEDIUM,
            explanation='Kenaikan = (150 - 120) / 120 × 100% = 30 / 120 × 100% = 25%.',
            options=[
                {'text': '20%', 'is_correct': False},
                {'text': '25%', 'is_correct': True},
                {'text': '30%', 'is_correct': False},
                {'text': '35%', 'is_correct': False},
            ],
            category=categories['UTBK'],
            subject=subject,
            topic=topic,
            bank=bank,
            author=author,
            order=7,
            stimulus=stimulus,
        )
        v_utbk_num = _get_or_create_published_version(
            text='Jika target pertumbuhan linear 30 MW per tahun tercapai, berapakah kapasitas PLTS (dalam MW) pada tahun 2027? (Tulis angkanya saja)',
            qtype=Question.QuestionType.NUMERICAL,
            difficulty=Question.Difficulty.MEDIUM,
            explanation='2025 = 150 MW → 2026 = 180 MW → 2027 = 210 MW.',
            options=[],
            category=categories['UTBK'],
            subject=subject,
            topic=topic,
            bank=bank,
            author=author,
            order=8,
            stimulus=stimulus,
            expected_answer_text='210',
            numerical_tolerance=Decimal('0.01000'),
        )

        utbk_exam, _ = Exam.objects.get_or_create(
            title=UTBK_EXAM_TITLE,
            defaults={
                'description': 'Simulasi persiapan UTBK-SNBT dengan wacana stimulus bersama dan soal isian numerik otomatis.',
                'category': categories['UTBK'],
                'market_category': market_categories['EDUCATION'],
                'education_level': education_levels['SMA_SMK'],
                'exam_type': exam_types['TRYOUT'],
                'duration': 40,
                'is_active': True,
                'is_free': True,
                'shuffle_options': True,
                'assessment_status': AssessmentStatus.PREPARATION_SIMULATION,
                'disclaimer_text': UTBK_SIMULATION_DISCLAIMER,
            },
        )
        if not utbk_exam.revisions.filter(status=AssessmentRevision.Status.PUBLISHED).exists():
            publish_assessment_revision(
                create_draft_revision(utbk_exam, created_by=admin),
                section_specs=[
                    {
                        'code': 'LITERASI',
                        'name': 'Literasi & Penalaran Matematika',
                        'duration_minutes': 40,
                        'scoring_method': AssessmentSectionSnapshot.ScoringMethod.STANDARD,
                    },
                ],
                item_specs=[
                    {'question_version': v_utbk_lit, 'weight': Decimal('5.000'), 'section_code': 'LITERASI'},
                    {'question_version': v_utbk_num, 'weight': Decimal('5.000'), 'section_code': 'LITERASI'},
                ],
            )

        # 4. Seed Demo Tryout Packages & Vouchers (Free, Manual/Paid, School Access Code)
        pkg_starter, _ = TryoutPackage.objects.get_or_create(
            code='PKG-STARTER-FREE',
            defaults={
                'slug': 'starter-tryout-gratis-2026',
                'title': 'Starter Tryout & Diagnostic Test Gratis',
                'subtitle': 'Cocok untuk mencoba simulasi CAT GIRAS tanpa biaya',
                'description': 'Akses gratis simulasi pilihan ganda, kompleks, dan esai lengkap dengan rapor skor otomatis.',
                'category': categories['UJIAN_SEKOLAH'],
                'market_category': market_categories['EDUCATION'],
                'education_level': education_levels['SMA_SMK'],
                'exam_type': exam_types['DIAGNOSTIC'],
                'badge': 'GRATIS',
                'highlights': [
                    'Akses langsung tanpa pembayaran',
                    'Simulasi CAT dengan timer & auto-save offline',
                    'Pembahasan & rapor skor otomatis',
                ],
                'price_idr': 0,
                'duration_days': 0,
                'is_active': True,
                'is_featured': False,
                'display_order': 1,
                'assessment_status': AssessmentStatus.PREPARATION_SIMULATION,
            },
        )
        pkg_starter.exams.add(demo_exam)

        pkg_cpns, _ = TryoutPackage.objects.get_or_create(
            code='PKG-CPNS-2026',
            defaults={
                'slug': 'paket-tryout-skd-cpns-2026',
                'title': 'Paket Intensif SKD CPNS 2026 (TWK • TIU • TKP)',
                'subtitle': COMPLIANT_CPNS_PACKAGE_SUBTITLE,
                'description': 'Latihan terstruktur SKD CPNS dengan ringkasan skor per subtest, pembahasan detail, dan peringkat simulasi.',
                'category': categories['CPNS'],
                'market_category': market_categories['GOVERNMENT_SELECTION'],
                'education_level': education_levels['UMUM'],
                'exam_type': exam_types['TRYOUT'],
                'badge': 'BEST SELLER',
                'highlights': [
                    'Subtest lengkap TWK, TIU & TKP (bobot opsi 1-5)',
                    'Evaluasi ambang batas (passing grade) simulasi per subtest',
                    'Peringkat simulasi & pembahasan lengkap',
                    'Masa aktif akses 12 bulan',
                ],
                'price_idr': 49000,
                'original_price_idr': 99000,
                'duration_days': 365,
                'is_active': True,
                'is_featured': True,
                'display_order': 2,
                'assessment_status': AssessmentStatus.PREPARATION_SIMULATION,
                'disclaimer_text': CPNS_SIMULATION_DISCLAIMER,
            },
        )
        if pkg_cpns.subtitle == LEGACY_CPNS_PACKAGE_SUBTITLE:
            pkg_cpns.subtitle = COMPLIANT_CPNS_PACKAGE_SUBTITLE
            pkg_cpns.disclaimer_text = pkg_cpns.disclaimer_text or CPNS_SIMULATION_DISCLAIMER
            pkg_cpns.save(update_fields=['subtitle', 'disclaimer_text', 'updated_at'])
        pkg_cpns.exams.add(cpns_exam)

        pkg_utbk, _ = TryoutPackage.objects.get_or_create(
            code='PKG-UTBK-2026',
            defaults={
                'slug': 'paket-tryout-utbk-snbt-2026',
                'title': 'Paket Super Intensif UTBK-SNBT 2026',
                'subtitle': 'Simulasi persiapan Literasi, Penalaran Matematika (KaTeX) & wacana stimulus bersama',
                'description': 'Dirancang untuk siswa SMA/SMK/MA persiapan masuk PTN dengan soal wacana dan numerik otomatis.',
                'category': categories['UTBK'],
                'market_category': market_categories['EDUCATION'],
                'education_level': education_levels['SMA_SMK'],
                'exam_type': exam_types['TRYOUT'],
                'badge': 'POPULER UTBK',
                'highlights': [
                    'Wacana stimulus bersama & soal numerik otomatis',
                    'Rendering rumus matematika tajam (KaTeX)',
                    'Acak opsi jawaban & pembahasan lengkap',
                    'Masa aktif akses 8 bulan',
                ],
                'price_idr': 59000,
                'original_price_idr': 119000,
                'duration_days': 240,
                'is_active': True,
                'is_featured': True,
                'display_order': 3,
                'assessment_status': AssessmentStatus.PREPARATION_SIMULATION,
                'disclaimer_text': UTBK_SIMULATION_DISCLAIMER,
            },
        )
        pkg_utbk.exams.add(utbk_exam)

        Voucher.objects.get_or_create(
            code='GIRAS50',
            defaults={
                'description': 'Diskon 50% promo peluncuran semua paket tryout',
                'discount_type': Voucher.DiscountType.PERCENT,
                'discount_value': 50,
                'max_uses': 500,
                'is_active': True,
                'created_by': admin,
            },
        )
        Voucher.objects.get_or_create(
            code='SEKOLAHGRATIS',
            defaults={
                'description': 'Kode akses gratis 100% mitra sekolah untuk Paket UTBK-SNBT 2026',
                'discount_type': Voucher.DiscountType.FREE_ACCESS,
                'discount_value': 100,
                'package': pkg_utbk,
                'max_uses': 200,
                'is_active': True,
                'created_by': admin,
            },
        )

        self.stdout.write(self.style.SUCCESS('Demo data GIRAS (CPNS, UTBK, Sekolah) siap digunakan!'))
        self.stdout.write('Akun demo lokal (password: password123):')
        for username, _, role, _ in DEMO_USERS:
            self.stdout.write(f'  - {username} ({role})')
        self.stdout.write(f'Exam siap uji: #{demo_exam.id} "{demo_exam.title}", #{cpns_exam.id} "{cpns_exam.title}", #{utbk_exam.id} "{utbk_exam.title}"')
        self.stdout.write('Voucher demo: GIRAS50 (diskon 50%), SEKOLAHGRATIS (kode akses 100% gratis UTBK)')
