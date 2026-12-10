from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase
from rest_framework.test import APIClient

from billing.models import TryoutPackage
from config.permissions import (
    ROLE_ADMIN,
    ROLE_AUTHOR,
    ROLE_PARTICIPANT,
    ROLE_REVIEWER,
    assign_role,
)
from questions.models import Question, QuestionVersion, QuestionVersionOption

from .models import (
    AssessmentBlueprint,
    AssessmentItemSnapshot,
    AssessmentOptionSnapshot,
    AssessmentRevision,
    AssessmentStatus,
    BlueprintRule,
    Exam,
)
from .services import (
    AssessmentPublishError,
    AssessmentRevisionStateError,
    publish_assessment_revision,
)

User = get_user_model()


def _create_question_version(
    *,
    text='Berapakah hasil 2 + 2?',
    workflow_status=QuestionVersion.WorkflowStatus.PUBLISHED,
    question_type=Question.QuestionType.SINGLE_CHOICE,
    options=None,
    explanation='2 + 2 = 4',
):
    question = Question.objects.create(
        exam=None,
        question_text=text,
        order=1,
        question_type=question_type,
        explanation=explanation,
    )
    version = QuestionVersion.objects.create(
        question=question,
        version_number=1,
        workflow_status=workflow_status,
        question_text=text,
        question_type=question_type,
        explanation=explanation,
    )
    option_list = options if options is not None else [
        ('3', False),
        ('4', True),
    ]
    for index, (option_text, is_correct) in enumerate(option_list, start=1):
        QuestionVersionOption.objects.create(
            version=version,
            option_text=option_text,
            order=index,
            is_correct=is_correct,
        )
    return version


class AssessmentPublishAndImmutabilityTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.admin_user = User.objects.create_user(username='admin_exam', password='password123')
        assign_role(self.admin_user, ROLE_ADMIN)
        self.participant_user = User.objects.create_user(
            username='participant_exam',
            password='password123',
        )
        assign_role(self.participant_user, ROLE_PARTICIPANT)
        self.client.force_authenticate(user=self.admin_user)

        self.exam = Exam.objects.create(title='Matematika Dasar', duration=45)
        self.inactive_exam = Exam.objects.create(
            title='Arsip Ujian',
            duration=30,
            is_active=False,
        )

    def test_exam_list_and_detail_only_return_active_exams(self):
        list_response = self.client.get('/api/exams/')
        self.assertEqual(list_response.status_code, 200)
        returned_ids = [item['id'] for item in list_response.data]
        self.assertIn(self.exam.id, returned_ids)
        self.assertNotIn(self.inactive_exam.id, returned_ids)

        inactive_detail = self.client.get(f'/api/exams/{self.inactive_exam.id}/')
        self.assertEqual(inactive_detail.status_code, 404)

    def test_publish_revision_freezes_snapshots_and_retires_previous_revision(self):
        v1 = _create_question_version(text='Soal versi 1')
        v2 = _create_question_version(text='Soal versi 2', explanation='Pembahasan v2')

        rev1 = AssessmentRevision.objects.create(exam=self.exam, revision_number=1)
        published_rev1 = publish_assessment_revision(
            rev1,
            item_specs=[{'question_version': v1, 'weight': Decimal('2.000')}],
        )

        self.assertEqual(published_rev1.status, AssessmentRevision.Status.PUBLISHED)
        self.assertIsNotNone(published_rev1.published_at)
        item = published_rev1.items.get()
        self.assertEqual(item.question_type_snapshot, Question.QuestionType.SINGLE_CHOICE)
        self.assertEqual(item.question_text_snapshot, 'Soal versi 1')
        self.assertEqual(item.weight, Decimal('2.000'))
        self.assertEqual(item.options.count(), 2)

        rev2 = AssessmentRevision.objects.create(exam=self.exam, revision_number=2)
        publish_assessment_revision(rev2, item_specs=[v2])

        published_rev1.refresh_from_db()
        rev2.refresh_from_db()
        self.assertEqual(published_rev1.status, AssessmentRevision.Status.RETIRED)
        self.assertEqual(rev2.status, AssessmentRevision.Status.PUBLISHED)

    def test_publish_rejects_draft_question_version(self):
        draft_version = _create_question_version(
            workflow_status=QuestionVersion.WorkflowStatus.DRAFT,
        )
        revision = AssessmentRevision.objects.create(exam=self.exam, revision_number=1)

        with self.assertRaises(AssessmentPublishError):
            publish_assessment_revision(revision, item_specs=[draft_version])

        revision.refresh_from_db()
        self.assertEqual(revision.status, AssessmentRevision.Status.DRAFT)
        self.assertEqual(revision.items.count(), 0)

    def test_published_snapshots_cannot_be_modified_added_or_deleted(self):
        version = _create_question_version()
        revision = AssessmentRevision.objects.create(exam=self.exam, revision_number=1)
        publish_assessment_revision(revision, item_specs=[version])

        item = revision.items.get()
        option = item.options.first()

        item.question_text_snapshot = 'Diubah paksa'
        with self.assertRaises(ValidationError):
            item.save()

        with self.assertRaises(ValidationError):
            item.delete()

        option.option_text_snapshot = 'Opsi diubah'
        with self.assertRaises(ValidationError):
            option.save()

        with self.assertRaises(ValidationError):
            option.delete()

        with self.assertRaises(ValidationError):
            AssessmentItemSnapshot.objects.create(
                revision=revision,
                question_version=version,
                question_order=2,
                question_text_snapshot='Injected',
            )

        with self.assertRaises(ValidationError):
            AssessmentOptionSnapshot.objects.create(
                item=item,
                source_option=version.options.first(),
                option_text_snapshot='Injected',
                option_order=99,
            )

    def test_publish_revision_api_endpoint(self):
        version = _create_question_version(text='API publish test')
        revision = AssessmentRevision.objects.create(exam=self.exam, revision_number=1)

        response = self.client.post(
            f'/api/exams/revisions/{revision.id}/publish/',
            data={
                'items': [
                    {'question_version_id': version.id, 'weight': '1.500'},
                ],
            },
            format='json',
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['status'], AssessmentRevision.Status.PUBLISHED)
        self.assertEqual(response.data['item_count'], 1)

        # Publishing again returns 409 Conflict
        second_response = self.client.post(
            f'/api/exams/revisions/{revision.id}/publish/',
            data={},
            format='json',
        )
        self.assertEqual(second_response.status_code, 409)
        with self.assertRaises(AssessmentRevisionStateError):
            publish_assessment_revision(revision)

    def test_jwt_auth_me_setup_roles_and_rbac_enforcement(self):
        call_command('setup_roles')

        anon = APIClient()
        self.assertEqual(anon.get('/api/exams/').status_code, 401)

        # Obtain JWT token for participant
        token_res = anon.post(
            '/api/auth/token/',
            data={'username': 'participant_exam', 'password': 'password123'},
            format='json',
        )
        self.assertEqual(token_res.status_code, 200)
        access_token = token_res.data['access']
        refresh_token = token_res.data['refresh']

        # Refresh JWT token
        refresh_res = anon.post(
            '/api/auth/token/refresh/',
            data={'refresh': refresh_token},
            format='json',
        )
        self.assertEqual(refresh_res.status_code, 200)
        self.assertIn('access', refresh_res.data)

        # Authenticated /api/auth/me/
        jwt_client = APIClient()
        jwt_client.credentials(HTTP_AUTHORIZATION=f'Bearer {access_token}')
        me_res = jwt_client.get('/api/auth/me/')
        self.assertEqual(me_res.status_code, 200)
        self.assertEqual(me_res.data['username'], 'participant_exam')
        self.assertEqual(me_res.data['roles'], [ROLE_PARTICIPANT])

        # Participant can list active exams, but CANNOT publish revision
        self.assertEqual(jwt_client.get('/api/exams/').status_code, 200)
        revision = AssessmentRevision.objects.create(exam=self.exam, revision_number=1)
        forbidden_pub = jwt_client.post(
            f'/api/exams/revisions/{revision.id}/publish/',
            data={},
            format='json',
        )
        self.assertEqual(forbidden_pub.status_code, 403)

        # Author and Reviewer also cannot publish exam revision (Admin only)
        reviewer = User.objects.create_user(username='rev_only', password='password123')
        assign_role(reviewer, ROLE_REVIEWER)
        author = User.objects.create_user(username='auth_only', password='password123')
        assign_role(author, ROLE_AUTHOR)
        for non_admin in (reviewer, author):
            client = APIClient()
            client.force_authenticate(user=non_admin)
            self.assertEqual(
                client.post(f'/api/exams/revisions/{revision.id}/publish/', data={}, format='json').status_code,
                403,
            )

    def test_openapi_schema_exam_crud_and_blueprint_revision_generation(self):
        # OpenAPI schema and Swagger docs render cleanly
        schema_res = self.client.get('/api/schema/')
        self.assertEqual(schema_res.status_code, 200)
        docs_res = self.client.get('/api/docs/')
        self.assertEqual(docs_res.status_code, 200)

        # Admin creates and updates an exam
        create_res = self.client.post(
            '/api/exams/',
            data={'title': 'Tryout Blueprint', 'duration': 90},
            format='json',
        )
        self.assertEqual(create_res.status_code, 201)
        new_exam_id = create_res.data['id']

        patch_res = self.client.patch(
            f'/api/exams/{new_exam_id}/',
            data={'duration': 75},
            format='json',
        )
        self.assertEqual(patch_res.status_code, 200)
        self.assertEqual(patch_res.data['duration'], 75)

        # Create blueprint with a rule requiring 2 EASY SINGLE_CHOICE published questions
        bp = AssessmentBlueprint.objects.create(code='BP-MATH', name='Blueprint Matematika')
        BlueprintRule.objects.create(
            blueprint=bp,
            difficulty_code=Question.Difficulty.EASY,
            question_type=Question.QuestionType.SINGLE_CHOICE,
            quantity=2,
            weight=Decimal('5.000'),
        )

        # Insufficient questions -> 400
        fail_res = self.client.post(
            f'/api/exams/{new_exam_id}/revisions/',
            data={'blueprint_id': bp.id, 'seed': 42},
            format='json',
        )
        self.assertEqual(fail_res.status_code, 400)

        # Create 2 PUBLISHED EASY questions
        for idx in range(1, 3):
            v = _create_question_version(text=f'Soal blueprint {idx}')
            v.difficulty = Question.Difficulty.EASY
            v.save(update_fields=['difficulty'])

        gen_rev = self.client.post(
            f'/api/exams/{new_exam_id}/revisions/',
            data={'blueprint_id': bp.id, 'seed': 42},
            format='json',
        )
        self.assertEqual(gen_rev.status_code, 201)
        self.assertEqual(gen_rev.data['status'], AssessmentRevision.Status.DRAFT)
        self.assertEqual(gen_rev.data['item_count'], 2)

        # Publish the blueprint-generated revision without passing item_specs
        pub_res = self.client.post(
            f"/api/exams/revisions/{gen_rev.data['id']}/publish/",
            data={},
            format='json',
        )
        self.assertEqual(pub_res.status_code, 200)
        self.assertEqual(pub_res.data['status'], AssessmentRevision.Status.PUBLISHED)
        self.assertEqual(pub_res.data['item_count'], 2)

        # List revisions for exam
        revs_res = self.client.get(f'/api/exams/{new_exam_id}/revisions/')
        self.assertEqual(revs_res.status_code, 200)
        self.assertEqual(len(revs_res.data), 1)

    def test_seed_demo_command_is_idempotent(self):
        call_command('seed_demo')
        call_command('seed_demo')

        demo_exam = Exam.objects.get(title='Tryout Demo GIRAS 2026')
        published_revs = demo_exam.revisions.filter(status=AssessmentRevision.Status.PUBLISHED)
        self.assertEqual(published_revs.count(), 1)
        self.assertEqual(published_revs.first().items.count(), 3)
        self.assertTrue(User.objects.filter(username='peserta_demo').exists())
        self.assertTrue(User.objects.filter(username='admin_demo').exists())

    def test_exam_assessment_status_defaults_custom_disclaimer_and_legacy_patch(self):
        # Legacy POST payload without assessment_status or disclaimer_text
        create_res = self.client.post(
            '/api/exams/',
            data={'title': 'Tryout TPS Persiapan', 'duration': 60},
            format='json',
        )
        self.assertEqual(create_res.status_code, 201)
        exam_id = create_res.data['id']
        self.assertEqual(
            create_res.data['assessment_status'],
            AssessmentStatus.PREPARATION_SIMULATION,
        )
        self.assertEqual(create_res.data['assessment_status_label'], 'Simulasi Persiapan')
        self.assertEqual(create_res.data['disclaimer_text'], '')
        self.assertIn('bukan ujian resmi', create_res.data['effective_disclaimer'].lower())

        # Admin updates assessment_status & custom disclaimer_text
        custom_disclaimer = 'Ujian internal penilaian semester SMAN 1 Contoh.'
        patch_res = self.client.patch(
            f'/api/exams/{exam_id}/',
            data={
                'assessment_status': AssessmentStatus.INSTITUTIONAL_INTERNAL,
                'disclaimer_text': custom_disclaimer,
            },
            format='json',
        )
        self.assertEqual(patch_res.status_code, 200)
        self.assertEqual(
            patch_res.data['assessment_status'],
            AssessmentStatus.INSTITUTIONAL_INTERNAL,
        )
        self.assertEqual(patch_res.data['assessment_status_label'], 'Ujian Internal Institusi')
        self.assertEqual(patch_res.data['effective_disclaimer'], custom_disclaimer)

        # Invalid assessment_status rejected with 400
        bad_res = self.client.patch(
            f'/api/exams/{exam_id}/',
            data={'assessment_status': 'INVALID_STATUS'},
            format='json',
        )
        self.assertEqual(bad_res.status_code, 400)

        # Legacy PATCH omitting new fields must NOT overwrite existing values
        legacy_patch = self.client.patch(
            f'/api/exams/{exam_id}/',
            data={'duration': 75},
            format='json',
        )
        self.assertEqual(legacy_patch.status_code, 200)
        self.assertEqual(legacy_patch.data['duration'], 75)
        self.assertEqual(
            legacy_patch.data['assessment_status'],
            AssessmentStatus.INSTITUTIONAL_INTERNAL,
        )
        self.assertEqual(legacy_patch.data['disclaimer_text'], custom_disclaimer)

    def test_seed_demo_complies_with_section_14_labels_and_cleans_legacy_subtitle(self):
        call_command('seed_demo')

        for exam in Exam.objects.all():
            self.assertEqual(exam.assessment_status, AssessmentStatus.PREPARATION_SIMULATION)
            self.assertTrue(exam.get_effective_disclaimer())

        pkg_cpns = TryoutPackage.objects.get(code='PKG-CPNS-2026')
        self.assertEqual(pkg_cpns.assessment_status, AssessmentStatus.PREPARATION_SIMULATION)
        self.assertNotIn('Simulasi CAT BKN', pkg_cpns.subtitle)
        self.assertIn('bukan ujian resmi', pkg_cpns.get_effective_disclaimer().lower())

        # Simulate legacy seeded subtitle and re-run seed_demo -> auto-cleaned idempotently
        pkg_cpns.subtitle = 'Simulasi CAT BKN lengkap dengan bobot TKP 1-5 & passing grade subtest'
        pkg_cpns.save(update_fields=['subtitle'])
        call_command('seed_demo')
        pkg_cpns.refresh_from_db()
        self.assertNotIn('Simulasi CAT BKN', pkg_cpns.subtitle)
