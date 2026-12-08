import csv
import io
from decimal import Decimal

from django.contrib.auth import get_user_model
from rest_framework.test import APIClient, APITestCase

from config.permissions import (
    ROLE_ADMIN,
    ROLE_PARTICIPANT,
    assign_role,
    ensure_default_roles,
)
from exams.models import Exam
from exams.services import create_draft_revision, publish_assessment_revision
from questions.models import Question, QuestionVersion, QuestionVersionOption

from .models import Attempt, AttemptProctoringEvent

User = get_user_model()


class ExamProctoringTests(APITestCase):
    def setUp(self):
        ensure_default_roles()
        self.admin = User.objects.create_user(username='proc_admin', password='password123')
        assign_role(self.admin, ROLE_ADMIN)

        self.participant = User.objects.create_user(username='proc_siswa', password='password123')
        assign_role(self.participant, ROLE_PARTICIPANT)

        self.exam = Exam.objects.create(
            title='Tryout Anti-Curang Test',
            duration=30,
            is_free=True,
            require_fullscreen=True,
            disable_copy_paste=True,
            max_violations=3,
            auto_submit_on_violation=True,
        )
        q = Question.objects.create(exam=None, question_text='2 + 2 = ?', order=1)
        v = QuestionVersion.objects.create(
            question=q,
            version_number=1,
            workflow_status=QuestionVersion.WorkflowStatus.PUBLISHED,
            question_text='2 + 2 = ?',
        )
        QuestionVersionOption.objects.create(version=v, option_text='4', order=1, is_correct=True)
        QuestionVersionOption.objects.create(version=v, option_text='5', order=2, is_correct=False)
        publish_assessment_revision(
            create_draft_revision(self.exam, created_by=self.admin),
            item_specs=[{'question_version': v, 'weight': Decimal('10.000')}],
        )

        self.participant_client = APIClient()
        self.participant_client.force_authenticate(user=self.participant)
        self.admin_client = APIClient()
        self.admin_client.force_authenticate(user=self.admin)

    def test_proctoring_events_multi_session_auto_submit_summary_and_csv(self):
        start = self.participant_client.post(f'/api/attempts/exams/{self.exam.id}/start/')
        self.assertEqual(start.status_code, 201)
        attempt_id = start.data['id']

        # 1. Informational event does NOT increase violation count
        info_res = self.participant_client.post(
            f'/api/attempts/{attempt_id}/proctoring-events/',
            data={
                'event_type': AttemptProctoringEvent.EventType.FULLSCREEN_ENTER,
                'client_session_id': 'tab-session-1',
            },
            format='json',
        )
        self.assertEqual(info_res.status_code, 201)
        self.assertEqual(info_res.data['violation_count'], 0)
        self.assertFalse(info_res.data['auto_submitted'])

        # 2. First violation: TAB_SWITCH
        v1 = self.participant_client.post(
            f'/api/attempts/{attempt_id}/proctoring-events/',
            data={
                'event_type': AttemptProctoringEvent.EventType.TAB_SWITCH,
                'client_session_id': 'tab-session-1',
                'metadata': {'reason': 'hidden'},
            },
            format='json',
        )
        self.assertEqual(v1.status_code, 201)
        self.assertEqual(v1.data['violation_count'], 1)
        self.assertFalse(v1.data['session_conflict'])
        self.assertFalse(v1.data['auto_submitted'])

        # 3. Different client_session_id + COPY_ATTEMPT triggers MULTIPLE_SESSION + COPY_ATTEMPT -> reaches 3 -> AUTO-SUBMIT!
        v2 = self.participant_client.post(
            f'/api/attempts/{attempt_id}/proctoring-events/',
            data={
                'event_type': AttemptProctoringEvent.EventType.COPY_ATTEMPT,
                'client_session_id': 'tab-session-2-other-device',
            },
            format='json',
        )
        self.assertEqual(v2.status_code, 201)
        self.assertTrue(v2.data['session_conflict'])
        self.assertEqual(v2.data['violation_count'], 3)
        self.assertTrue(v2.data['auto_submitted'])
        self.assertEqual(v2.data['attempt_status'], Attempt.Status.SUBMITTED)

        # 4. Participant cannot access exam-level proctoring summary (403)
        denied = self.participant_client.get(
            f'/api/attempts/exams/{self.exam.id}/proctoring-summary/'
        )
        self.assertEqual(denied.status_code, 403)

        # 5. Staff/Admin gets aggregated proctoring summary
        summary_res = self.admin_client.get(
            f'/api/attempts/exams/{self.exam.id}/proctoring-summary/'
        )
        self.assertEqual(summary_res.status_code, 200)
        self.assertEqual(summary_res.data['count'], 1)
        self.assertEqual(len(summary_res.data['results']), 1)
        row = summary_res.data['results'][0]
        self.assertEqual(row['attempt_id'], attempt_id)
        self.assertEqual(row['violation_count'], 3)
        self.assertEqual(row['event_breakdown']['TAB_SWITCH'], 1)
        self.assertEqual(row['event_breakdown']['MULTIPLE_SESSION'], 1)
        self.assertEqual(row['event_breakdown']['COPY_ATTEMPT'], 1)

        # 6. Export CSV includes Pelanggaran Integritas column with count = 3
        csv_res = self.admin_client.get(f'/api/attempts/exams/{self.exam.id}/export-csv/')
        self.assertEqual(csv_res.status_code, 200)
        rows = list(csv.reader(io.StringIO(csv_res.content.decode('utf-8-sig'))))
        header, data_row = rows[0], rows[1]
        row_dict = dict(zip(header, data_row, strict=True))
        self.assertEqual(row_dict['Pelanggaran Integritas'], '3')
