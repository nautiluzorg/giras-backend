from django.contrib.auth import get_user_model
from rest_framework.test import APIClient, APITestCase

from config.permissions import (
    ROLE_ADMIN,
    ROLE_AUTHOR,
    ROLE_PARTICIPANT,
    assign_role,
    ensure_default_roles,
)
from exams.models import AssessmentRevision, Exam
from questions.models import Question, QuestionVersion, QuestionVersionOption, Subject

User = get_user_model()


class AssessmentBlueprintAPITests(APITestCase):
    def setUp(self):
        ensure_default_roles()

        self.admin = User.objects.create_user(username='bp_admin', password='Password123!')
        assign_role(self.admin, ROLE_ADMIN)

        self.author = User.objects.create_user(username='bp_author', password='Password123!')
        assign_role(self.author, ROLE_AUTHOR)

        self.participant = User.objects.create_user(username='bp_peserta', password='Password123!')
        assign_role(self.participant, ROLE_PARTICIPANT)

        self.admin_client = APIClient()
        self.admin_client.force_authenticate(user=self.admin)

        self.author_client = APIClient()
        self.author_client.force_authenticate(user=self.author)

        self.participant_client = APIClient()
        self.participant_client.force_authenticate(user=self.participant)

        self.subj_twk = Subject.objects.create(code='TWK-BP', name='TWK Blueprint')
        self.subj_tiu = Subject.objects.create(code='TIU-BP', name='TIU Blueprint')

        self.exam = Exam.objects.create(title='Simulasi Persiapan Blueprint', duration=60, is_free=True)
        self._make_published_question(self.subj_twk, 'Soal TWK 1', 1)
        self._make_published_question(self.subj_tiu, 'Soal TIU 1', 2)

    def _make_published_question(self, subject: Subject, text: str, order: int):
        q = Question.objects.create(
            question_text=text,
            question_type=Question.QuestionType.SINGLE_CHOICE,
            order=order,
            subject=subject,
        )
        qv = QuestionVersion.objects.create(
            question=q,
            version_number=1,
            question_text=text,
            question_type=Question.QuestionType.SINGLE_CHOICE,
            workflow_status=QuestionVersion.WorkflowStatus.PUBLISHED,
            subject=subject,
        )
        QuestionVersionOption.objects.create(version=qv, option_text='Benar', order=1, is_correct=True)
        QuestionVersionOption.objects.create(version=qv, option_text='Salah', order=2, is_correct=False)
        return qv

    def test_blueprint_crud_rules_rbac_and_sectioned_draft_generation(self):
        # Participant blocked -> 403; Author can GET (200) but cannot POST (403)
        self.assertEqual(self.participant_client.get('/api/exams/blueprints/').status_code, 403)
        self.assertEqual(self.author_client.get('/api/exams/blueprints/').status_code, 200)
        self.assertEqual(
            self.author_client.post(
                '/api/exams/blueprints/',
                data={'code': 'BP-NO', 'name': 'Tidak Boleh'},
                format='json',
            ).status_code,
            403,
        )

        # Admin creates Blueprint with version_label, regulation_reference, and 1 nested rule
        create_res = self.admin_client.post(
            '/api/exams/blueprints/',
            data={
                'code': 'BP-SKD-2026',
                'name': 'Kisi-Kisi Simulasi SKD 2026',
                'version_label': 'v2026.1',
                'regulation_reference': 'Kepmenpanrb Simulasi 2026',
                'rules': [
                    {
                        'subject': self.subj_twk.id,
                        'section_code': 'TWK',
                        'section_name': 'Tes Wawasan Kebangsaan',
                        'quantity': 1,
                        'weight': '5.000',
                    },
                ],
            },
            format='json',
        )
        self.assertEqual(create_res.status_code, 201)
        bp_id = create_res.data['id']
        self.assertEqual(create_res.data['version_label'], 'v2026.1')
        self.assertEqual(create_res.data['regulation_reference'], 'Kepmenpanrb Simulasi 2026')
        self.assertEqual(len(create_res.data['rules']), 1)

        # Add second rule via POST /api/exams/blueprints/<id>/rules/
        add_rule = self.admin_client.post(
            f'/api/exams/blueprints/{bp_id}/rules/',
            data={
                'subject': self.subj_tiu.id,
                'section_code': 'TIU',
                'section_name': 'Tes Intelegensi Umum',
                'quantity': 1,
                'weight': '5.000',
            },
            format='json',
        )
        self.assertEqual(add_rule.status_code, 201)
        rule2_id = add_rule.data['id']

        # Patch rule2 & blueprint metadata
        patch_rule = self.admin_client.patch(
            f'/api/exams/blueprints/{bp_id}/rules/{rule2_id}/',
            data={'section_name': 'TIU Numerik & Verbal'},
            format='json',
        )
        self.assertEqual(patch_rule.status_code, 200)
        self.assertEqual(patch_rule.data['section_name'], 'TIU Numerik & Verbal')

        patch_bp = self.admin_client.patch(
            f'/api/exams/blueprints/{bp_id}/',
            data={'version_label': 'v2026.2'},
            format='json',
        )
        self.assertEqual(patch_bp.status_code, 200)
        self.assertEqual(patch_bp.data['version_label'], 'v2026.2')
        self.assertEqual(len(patch_bp.data['rules']), 2)

        # Generate draft revision from blueprint -> automatically creates TWK & TIU sections
        rev_res = self.admin_client.post(
            f'/api/exams/{self.exam.id}/revisions/',
            data={'blueprint_id': bp_id, 'seed': 42},
            format='json',
        )
        self.assertEqual(rev_res.status_code, 201)
        revision = AssessmentRevision.objects.get(pk=rev_res.data['id'])
        sections = list(revision.sections.order_by('section_order'))
        self.assertEqual([s.code for s in sections], ['TWK', 'TIU'])
        self.assertEqual(sections[1].name, 'TIU Numerik & Verbal')

        items = list(revision.items.select_related('section').order_by('question_order'))
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0].section.code, 'TWK')
        self.assertEqual(items[1].section.code, 'TIU')

        # Publish generated draft revision cleanly
        pub_res = self.admin_client.post(
            f'/api/exams/revisions/{revision.id}/publish/',
            data={'retire_previous': True},
            format='json',
        )
        self.assertEqual(pub_res.status_code, 200)

        # Delete a rule cleanly -> 204
        del_res = self.admin_client.delete(f'/api/exams/blueprints/{bp_id}/rules/{rule2_id}/')
        self.assertEqual(del_res.status_code, 204)
        detail_after = self.author_client.get(f'/api/exams/blueprints/{bp_id}/')
        self.assertEqual(detail_after.status_code, 200)
        self.assertEqual(len(detail_after.data['rules']), 1)
