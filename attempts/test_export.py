import csv
import io
from decimal import Decimal

from django.contrib.auth import get_user_model
from rest_framework.test import APIClient, APITestCase

from accounts.models import ParticipantProfile
from config.permissions import (
    ROLE_ADMIN,
    ROLE_PARTICIPANT,
    assign_role,
    ensure_default_roles,
)
from exams.models import AssessmentSectionSnapshot, Exam
from exams.services import create_draft_revision, publish_assessment_revision
from questions.models import Question, QuestionVersion, QuestionVersionOption

User = get_user_model()


class ExamScoresExportCSVTests(APITestCase):
    def setUp(self):
        ensure_default_roles()
        self.admin = User.objects.create_user(username='exp_admin', password='password123')
        assign_role(self.admin, ROLE_ADMIN)

        self.participant = User.objects.create_user(
            username='exp_siswa',
            email='siswa@sman3.sch.id',
            password='password123',
        )
        assign_role(self.participant, ROLE_PARTICIPANT)
        ParticipantProfile.objects.create(
            user=self.participant,
            full_name='Siti Rahmawati',
            institution_name='SMAN 3 Bandung',
            province='Jawa Barat',
            city='Bandung',
        )

        self.exam = Exam.objects.create(title='Tryout SKD Export Test', duration=30, is_free=True)

        q1 = Question.objects.create(exam=None, question_text='TWK Q1', order=1)
        v1 = QuestionVersion.objects.create(
            question=q1,
            version_number=1,
            workflow_status=QuestionVersion.WorkflowStatus.PUBLISHED,
            question_text='TWK Q1',
        )
        QuestionVersionOption.objects.create(version=v1, option_text='Benar', order=1, is_correct=True)
        QuestionVersionOption.objects.create(version=v1, option_text='Salah', order=2, is_correct=False)

        q2 = Question.objects.create(exam=None, question_text='TIU Q1', order=2)
        v2 = QuestionVersion.objects.create(
            question=q2,
            version_number=1,
            workflow_status=QuestionVersion.WorkflowStatus.PUBLISHED,
            question_text='TIU Q1',
        )
        QuestionVersionOption.objects.create(version=v2, option_text='Benar', order=1, is_correct=True)
        QuestionVersionOption.objects.create(version=v2, option_text='Salah', order=2, is_correct=False)

        self.revision = publish_assessment_revision(
            create_draft_revision(self.exam, created_by=self.admin),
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
            ],
            item_specs=[
                {'question_version': v1, 'weight': Decimal('5.000'), 'section_code': 'TWK'},
                {'question_version': v2, 'weight': Decimal('5.000'), 'section_code': 'TIU'},
            ],
        )

        self.participant_client = APIClient()
        self.participant_client.force_authenticate(user=self.participant)
        self.admin_client = APIClient()
        self.admin_client.force_authenticate(user=self.admin)

    def test_export_exam_scores_csv_includes_profile_and_dynamic_subtests(self):
        # Participant completes attempt
        start = self.participant_client.post(f'/api/attempts/exams/{self.exam.id}/start/')
        self.assertEqual(start.status_code, 201)
        attempt_id = start.data['id']

        items = self.revision.items.prefetch_related('options').order_by('question_order')
        for item in items:
            correct_opt = item.options.get(is_correct_snapshot=True)
            self.participant_client.post(
                f'/api/attempts/{attempt_id}/responses/',
                data={'item_id': item.id, 'selected_option_id': correct_opt.id},
                format='json',
            )
        submit = self.participant_client.post(f'/api/attempts/{attempt_id}/submit/')
        self.assertEqual(submit.status_code, 200)

        # Participant cannot export class CSV
        denied = self.participant_client.get(f'/api/attempts/exams/{self.exam.id}/export-csv/')
        self.assertEqual(denied.status_code, 403)

        # Staff/Admin exports CSV cleanly
        res = self.admin_client.get(f'/api/attempts/exams/{self.exam.id}/export-csv/')
        self.assertEqual(res.status_code, 200)
        self.assertIn('text/csv', res['Content-Type'])
        self.assertTrue(res.content.startswith(b'\xef\xbb\xbf'))

        rows = list(csv.reader(io.StringIO(res.content.decode('utf-8-sig'))))
        self.assertEqual(len(rows), 2)
        header, data_row = rows[0], rows[1]
        self.assertIn('Skor TWK', header)
        self.assertIn('Skor TIU', header)
        row_dict = dict(zip(header, data_row, strict=True))
        self.assertEqual(row_dict['Peringkat'], '1')
        self.assertEqual(row_dict['Nama Lengkap'], 'Siti Rahmawati')
        self.assertEqual(row_dict['Instansi / Sekolah'], 'SMAN 3 Bandung')
        self.assertEqual(row_dict['Total Skor'], '10.00')
        self.assertEqual(row_dict['Status Kelulusan'], 'LULUS')
        self.assertEqual(row_dict['Skor TWK'], '5.00')
        self.assertEqual(row_dict['Skor TIU'], '5.00')
