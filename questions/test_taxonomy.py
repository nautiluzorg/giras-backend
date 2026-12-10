from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.test import override_settings
from rest_framework.test import APIClient, APITestCase

from billing.models import TryoutPackage
from config.permissions import (
    ROLE_ADMIN,
    ROLE_AUTHOR,
    ROLE_PARTICIPANT,
    assign_role,
    ensure_default_roles,
)
from exams.models import Exam
from questions.models import (
    AssessmentCategory,
    EducationLevel,
    ExamPromptProfile,
    ExamType,
    MarketCategory,
    QuestionVersion,
)
from questions.services.providers import (
    GeneratedOptionSchema,
    GeneratedQuestionBatchSchema,
    GeneratedQuestionSchema,
)

User = get_user_model()


class MasterTaxonomyCatalogTests(APITestCase):
    def setUp(self):
        cache.clear()
        ensure_default_roles()
        self.admin = User.objects.create_user(username='tax_admin', password='password123')
        assign_role(self.admin, ROLE_ADMIN)
        self.author = User.objects.create_user(username='tax_author', password='password123')
        assign_role(self.author, ROLE_AUTHOR)
        self.participant = User.objects.create_user(username='tax_part', password='password123')
        assign_role(self.participant, ROLE_PARTICIPANT)

        self.anon_client = APIClient()
        self.admin_client = APIClient()
        self.admin_client.force_authenticate(user=self.admin)
        self.author_client = APIClient()
        self.author_client.force_authenticate(user=self.author)
        self.participant_client = APIClient()
        self.participant_client.force_authenticate(user=self.participant)

    def test_admin_taxonomy_crud_rbac_public_endpoint_and_cache_invalidation(self):
        # Non-admin blocked from admin taxonomy endpoints
        for client in (self.participant_client, self.author_client):
            self.assertEqual(client.get('/api/catalog/admin/market-categories/').status_code, 403)
            self.assertEqual(client.get('/api/catalog/admin/education-levels/').status_code, 403)
            self.assertEqual(client.get('/api/catalog/admin/exam-categories/').status_code, 403)
            self.assertEqual(client.get('/api/catalog/admin/exam-types/').status_code, 403)

        # Admin creates MarketCategory, EducationLevel, ExamType, and ExamCategory
        mc_edu = self.admin_client.post(
            '/api/catalog/admin/market-categories/',
            data={'code': 'EDUCATION', 'name': 'Pendidikan', 'display_order': 1},
            format='json',
        )
        self.assertEqual(mc_edu.status_code, 201)
        mc_gov = self.admin_client.post(
            '/api/catalog/admin/market-categories/',
            data={'code': 'GOVERNMENT', 'name': 'Seleksi ASN', 'display_order': 2},
            format='json',
        )
        self.assertEqual(mc_gov.status_code, 201)

        lvl_sma = self.admin_client.post(
            '/api/catalog/admin/education-levels/',
            data={
                'code': 'SMA_SMK',
                'name': 'SMA / MA / SMK',
                'market_category': mc_edu.data['id'],
                'display_order': 1,
            },
            format='json',
        )
        self.assertEqual(lvl_sma.status_code, 201)
        self.assertEqual(lvl_sma.data['market_category_code'], 'EDUCATION')

        et_tryout = self.admin_client.post(
            '/api/catalog/admin/exam-types/',
            data={'code': 'TRYOUT', 'name': 'Tryout / Simulasi', 'display_order': 1},
            format='json',
        )
        self.assertEqual(et_tryout.status_code, 201)

        cat_tka = self.admin_client.post(
            '/api/catalog/admin/exam-categories/',
            data={
                'code': 'TKA',
                'name': 'Tes Kemampuan Akademik',
                'market_category': mc_edu.data['id'],
                'education_level_ids': [lvl_sma.data['id']],
                'display_order': 1,
            },
            format='json',
        )
        self.assertEqual(cat_tka.status_code, 201)
        self.assertEqual(cat_tka.data['education_level_codes'], ['SMA_SMK'])

        cat_pppk = self.admin_client.post(
            '/api/catalog/admin/exam-categories/',
            data={
                'code': 'PPPK',
                'name': 'Seleksi PPPK',
                'market_category': mc_gov.data['id'],
                'display_order': 2,
            },
            format='json',
        )
        self.assertEqual(cat_pppk.status_code, 201)

        # Public taxonomy endpoint (AllowAny) returns all 4 entities & supports filters
        pub_all = self.anon_client.get('/api/catalog/taxonomy/')
        self.assertEqual(pub_all.status_code, 200)
        self.assertEqual(len(pub_all.data['market_categories']), 2)
        self.assertEqual(len(pub_all.data['education_levels']), 1)
        self.assertEqual(len(pub_all.data['exam_categories']), 2)
        self.assertEqual(len(pub_all.data['exam_types']), 1)

        pub_edu = self.anon_client.get('/api/catalog/taxonomy/?market_category=EDUCATION')
        self.assertEqual(pub_edu.status_code, 200)
        self.assertEqual([c['code'] for c in pub_edu.data['exam_categories']], ['TKA'])

        pub_sma = self.anon_client.get('/api/catalog/taxonomy/?education_level=SMA_SMK')
        self.assertEqual(pub_sma.status_code, 200)
        self.assertEqual([c['code'] for c in pub_sma.data['exam_categories']], ['TKA'])

        # Admin PATCH invalidates public taxonomy cache
        patch_tka = self.admin_client.patch(
            f"/api/catalog/admin/exam-categories/{cat_tka.data['id']}/",
            data={'name': 'TKA Nasional'},
            format='json',
        )
        self.assertEqual(patch_tka.status_code, 200)
        pub_after = self.anon_client.get('/api/catalog/taxonomy/?market_category=EDUCATION')
        self.assertEqual(pub_after.data['exam_categories'][0]['name'], 'TKA Nasional')

        # Staff metadata endpoint exposes additive taxonomy lists
        meta = self.author_client.get('/api/questions/metadata/')
        self.assertEqual(meta.status_code, 200)
        self.assertTrue(any(m['code'] == 'EDUCATION' for m in meta.data['market_categories']))
        self.assertTrue(any(lvl['code'] == 'SMA_SMK' for lvl in meta.data['education_levels']))
        self.assertTrue(any(et['code'] == 'TRYOUT' for et in meta.data['exam_types']))

    def test_taxonomy_filtering_and_legacy_payload_compatibility_across_exams_packages_and_questions(self):
        mc_edu = MarketCategory.objects.create(code='EDUCATION', name='Pendidikan')
        mc_gov = MarketCategory.objects.create(code='GOVERNMENT', name='Pemerintah')
        lvl_sd = EducationLevel.objects.create(code='SD', name='SD / MI', market_category=mc_edu)
        lvl_umum = EducationLevel.objects.create(code='UMUM', name='Umum', market_category=mc_gov)
        et_diag = ExamType.objects.create(code='DIAGNOSTIC', name='Diagnostik')
        et_tryout = ExamType.objects.create(code='TRYOUT', name='Tryout')
        cat_tka = AssessmentCategory.objects.create(code='TKA', name='TKA', market_category=mc_edu)
        cat_cpns = AssessmentCategory.objects.create(code='CPNS', name='CPNS', market_category=mc_gov)

        # Create Exam with full taxonomy + legacy Exam without taxonomy
        exam_tka = self.admin_client.post(
            '/api/exams/',
            data={
                'title': 'Simulasi TKA SD',
                'duration': 45,
                'category': cat_tka.id,
                'market_category': mc_edu.id,
                'education_level': lvl_sd.id,
                'exam_type': et_diag.id,
            },
            format='json',
        )
        self.assertEqual(exam_tka.status_code, 201)
        self.assertEqual(exam_tka.data['education_level_code'], 'SD')
        self.assertEqual(exam_tka.data['exam_type_code'], 'DIAGNOSTIC')

        exam_legacy = self.admin_client.post(
            '/api/exams/',
            data={'title': 'Exam Legacy Tanpa Taxonomy', 'duration': 30},
            format='json',
        )
        self.assertEqual(exam_legacy.status_code, 201)
        self.assertIsNone(exam_legacy.data['education_level'])

        # Legacy PATCH must not wipe taxonomy fields on exam_tka
        exam_patch = self.admin_client.patch(
            f"/api/exams/{exam_tka.data['id']}/",
            data={'duration': 50},
            format='json',
        )
        self.assertEqual(exam_patch.status_code, 200)
        self.assertEqual(exam_patch.data['education_level'], lvl_sd.id)
        self.assertEqual(exam_patch.data['exam_type'], et_diag.id)

        # Filter GET /api/exams/ by taxonomy codes
        exams_sd = self.participant_client.get('/api/exams/?education_level=SD&exam_type=DIAGNOSTIC')
        self.assertEqual(exams_sd.status_code, 200)
        self.assertEqual([e['id'] for e in exams_sd.data], [exam_tka.data['id']])

        # Create packages and filter GET /api/billing/packages/
        pkg_tka = self.admin_client.post(
            '/api/billing/admin/packages/',
            data={
                'code': 'PKG-TKA-SD',
                'slug': 'paket-tka-sd',
                'title': 'Paket Persiapan TKA SD',
                'category': cat_tka.id,
                'market_category': mc_edu.id,
                'education_level': lvl_sd.id,
                'exam_type': et_diag.id,
                'price_idr': 0,
            },
            format='json',
        )
        self.assertEqual(pkg_tka.status_code, 201)
        self.assertEqual(pkg_tka.data['education_level_code'], 'SD')
        self.assertEqual(pkg_tka.data['exam_type_code'], 'DIAGNOSTIC')

        TryoutPackage.objects.create(
            code='PKG-CPNS-1',
            slug='paket-cpns-1',
            title='Paket Persiapan CPNS',
            category=cat_cpns,
            market_category=mc_gov,
            education_level=lvl_umum,
            exam_type=et_tryout,
            price_idr=49000,
        )

        pkgs_filtered = self.anon_client.get(
            '/api/billing/packages/?market_category=EDUCATION&education_level=SD&exam_type=DIAGNOSTIC'
        )
        self.assertEqual(pkgs_filtered.status_code, 200)
        self.assertEqual([p['code'] for p in pkgs_filtered.data], ['PKG-TKA-SD'])

        # Question manual authoring + branching preserves education_level + filter on versions list
        q_create = self.author_client.post(
            '/api/questions/',
            data={
                'question_text': 'Berapakah 6 x 7?',
                'question_type': 'SINGLE_CHOICE',
                'category_id': cat_tka.id,
                'education_level_id': lvl_sd.id,
                'options': [
                    {'option_text': '40', 'is_correct': False},
                    {'option_text': '42', 'is_correct': True},
                ],
            },
            format='json',
        )
        self.assertEqual(q_create.status_code, 201)
        self.assertEqual(q_create.data['education_level'], lvl_sd.id)

        v2 = self.author_client.post(
            f"/api/questions/{q_create.data['question']}/versions/",
            data={'revision_reason': 'Clone dengan education_level'},
            format='json',
        )
        self.assertEqual(v2.status_code, 201)
        self.assertEqual(v2.data['education_level'], lvl_sd.id)

        q_list = self.author_client.get(f'/api/questions/versions/?education_level_id={lvl_sd.id}')
        self.assertEqual(q_list.status_code, 200)
        self.assertEqual(q_list.data['count'], 2)
        self.assertTrue(
            QuestionVersion.objects.filter(pk=v2.data['id'], education_level=lvl_sd).exists()
        )

    def test_seed_demo_separates_education_levels_from_exam_categories_idempotently(self):
        call_command('seed_demo')
        call_command('seed_demo')

        self.assertTrue(MarketCategory.objects.filter(code='EDUCATION').exists())
        self.assertTrue(MarketCategory.objects.filter(code='GOVERNMENT_SELECTION').exists())
        self.assertTrue(EducationLevel.objects.filter(code='SD').exists())
        self.assertTrue(EducationLevel.objects.filter(code='SMP').exists())
        self.assertTrue(EducationLevel.objects.filter(code='SMA_SMK').exists())
        self.assertTrue(ExamType.objects.filter(code='TRYOUT').exists())
        self.assertTrue(ExamType.objects.filter(code='DIAGNOSTIC').exists())

        # ExamCategory (AssessmentCategory) must NOT mix SD/SMP/SMA as exam categories
        self.assertFalse(AssessmentCategory.objects.filter(code__in=['SD', 'SMP', 'SMA']).exists())
        self.assertTrue(AssessmentCategory.objects.filter(code='CPNS').exists())
        self.assertTrue(AssessmentCategory.objects.filter(code='PPPK').exists())
        self.assertTrue(AssessmentCategory.objects.filter(code='TKA').exists())
        self.assertTrue(AssessmentCategory.objects.filter(code='UJIAN_SEKOLAH').exists())

        cpns_exam = Exam.objects.get(title='Tryout SKD CPNS 2026 (TWK • TIU • TKP)')
        self.assertEqual(cpns_exam.market_category.code, 'GOVERNMENT_SELECTION')
        self.assertEqual(cpns_exam.education_level.code, 'UMUM')
        self.assertEqual(cpns_exam.exam_type.code, 'TRYOUT')

        pkg_utbk = TryoutPackage.objects.get(code='PKG-UTBK-2026')
        self.assertEqual(pkg_utbk.market_category.code, 'EDUCATION')
        self.assertEqual(pkg_utbk.education_level.code, 'SMA_SMK')
        self.assertEqual(pkg_utbk.exam_type.code, 'TRYOUT')

        # Seeded prompt profiles separate TKA from Ujian Sekolah & include PPPK
        self.assertTrue(ExamPromptProfile.objects.filter(code='TKA_SMA').exists())
        self.assertTrue(ExamPromptProfile.objects.filter(code='UJIAN_SEKOLAH_SMP').exists())
        self.assertTrue(ExamPromptProfile.objects.filter(code='PPPK_MANAJERIAL').exists())

    @override_settings(GEMINI_API_KEY='test-key')
    def test_dynamic_db_exam_prompt_profile_crud_metadata_and_ai_generation(self):
        cat_pppk = AssessmentCategory.objects.create(code='PPPK-DYN', name='PPPK')
        lvl_umum = EducationLevel.objects.create(code='UMUM-DYN', name='Umum')

        # Non-admin blocked from prompt-profiles admin CRUD
        self.assertEqual(
            self.author_client.get('/api/catalog/admin/prompt-profiles/').status_code,
            403,
        )

        # Admin creates a brand-new dynamic AI profile NOT in hardcoded fallback dict
        create_res = self.admin_client.post(
            '/api/catalog/admin/prompt-profiles/',
            data={
                'code': 'pppk_teknis_it',
                'name': 'Persiapan PPPK — Pranata Komputer',
                'guideline': 'Fokus pada arsitektur basis data, keamanan jaringan, dan layanan TI pemerintah.',
                'exam_category': cat_pppk.id,
                'education_level': lvl_umum.id,
                'default_option_count': 4,
                'default_weighted_scoring': False,
                'default_use_katex': False,
            },
            format='json',
        )
        self.assertEqual(create_res.status_code, 201)
        self.assertEqual(create_res.data['code'], 'PPPK_TEKNIS_IT')
        self.assertEqual(create_res.data['exam_category_code'], 'PPPK-DYN')

        # Staff metadata endpoint returns active prompt_profiles from DB
        meta = self.author_client.get('/api/questions/metadata/')
        self.assertEqual(meta.status_code, 200)
        self.assertTrue(
            any(p['code'] == 'PPPK_TEKNIS_IT' for p in meta.data['prompt_profiles'])
        )

        # AI generation endpoint accepts dynamic DB profile & embeds DB guideline in prompt
        batch = GeneratedQuestionBatchSchema(
            questions=[
                GeneratedQuestionSchema(
                    question_text='Indeks B-Tree paling efektif untuk query apa?',
                    question_type='SINGLE_CHOICE',
                    difficulty='MEDIUM',
                    language='id',
                    explanation='B-Tree optimal untuk pencarian kesamaan dan rentang.',
                    options=[
                        GeneratedOptionSchema(option_text='Pencarian rentang', is_correct=True),
                        GeneratedOptionSchema(option_text='Kompresi video', is_correct=False),
                        GeneratedOptionSchema(option_text='Enkripsi simetris', is_correct=False),
                        GeneratedOptionSchema(option_text='Routing BGP', is_correct=False),
                    ],
                )
            ]
        )
        fake_client = SimpleNamespace(
            models=SimpleNamespace(
                generate_content=lambda **kwargs: SimpleNamespace(
                    parsed=batch,
                    text=batch.model_dump_json(),
                    response_id='req-dyn-1',
                )
            )
        )
        with patch(
            'questions.services.providers.google_ai_studio._build_default_client',
            return_value=fake_client,
        ):
            gen_res = self.author_client.post(
                '/api/questions/ai-generation/',
                data={
                    'subject': 'Pranata Komputer',
                    'topic': 'Basis Data',
                    'quantity': 1,
                    'exam_profile': 'PPPK_TEKNIS_IT',
                },
                format='json',
            )
        self.assertEqual(gen_res.status_code, 201)
        from questions.models import AIGenerationRun

        run = AIGenerationRun.objects.get(pk=gen_res.data['id'])
        self.assertIn('keamanan jaringan', run.prompt_text)

        # Unknown exam_profile is rejected with 400
        bad_gen = self.author_client.post(
            '/api/questions/ai-generation/',
            data={
                'subject': 'Pranata Komputer',
                'topic': 'Basis Data',
                'quantity': 1,
                'exam_profile': 'UNKNOWN_PROFILE_XYZ',
            },
            format='json',
        )
        self.assertEqual(bad_gen.status_code, 400)
