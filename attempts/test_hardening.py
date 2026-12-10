from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase

from attempts.models import Attempt, AttemptScore
from config.permissions import (
    ROLE_ADMIN,
    ROLE_PARTICIPANT,
    assign_role,
    ensure_default_roles,
)
from exams.models import AssessmentRevision, Exam
from exams.services import publish_assessment_revision
from questions.models import Question, QuestionVersion, QuestionVersionOption

User = get_user_model()


class AttemptHardeningAndSQLLeaderboardTests(APITestCase):
    def setUp(self):
        ensure_default_roles()

        self.admin = User.objects.create_user(username='hard_att_admin', password='Password123!')
        assign_role(self.admin, ROLE_ADMIN)

        self.admin_client = APIClient()
        self.admin_client.force_authenticate(user=self.admin)

        self.exam = Exam.objects.create(title='Tryout Akbar Hardening', duration=60, is_free=True)
        q = Question.objects.create(
            exam=self.exam,
            question_text='10 + 5 = ?',
            question_type=Question.QuestionType.SINGLE_CHOICE,
            order=1,
        )
        qv = QuestionVersion.objects.create(
            question=q,
            version_number=1,
            question_text=q.question_text,
            question_type=Question.QuestionType.SINGLE_CHOICE,
            workflow_status=QuestionVersion.WorkflowStatus.PUBLISHED,
        )
        QuestionVersionOption.objects.create(version=qv, option_text='15', order=1, is_correct=True)
        QuestionVersionOption.objects.create(version=qv, option_text='12', order=2, is_correct=False)

        self.revision = publish_assessment_revision(
            AssessmentRevision.objects.create(exam=self.exam, revision_number=1),
            item_specs=[{'question_version': qv, 'weight': Decimal('100.000')}],
        )

    def test_attempt_participant_fk_integrity_and_invalid_admin_participant_id_400(self):
        # Admin passing nonexistent participant_id returns 400 (not 500 IntegrityError)
        bad_start = self.admin_client.post(
            f'/api/attempts/exams/{self.exam.id}/start/',
            data={'participant_id': 99999999},
            format='json',
        )
        self.assertEqual(bad_start.status_code, 400)

        # Real participant FK resolves .participant relation and preserves attempt with SET_NULL on delete
        temp_user = User.objects.create_user(username='temp_fk_user', password='Password123!')
        assign_role(temp_user, ROLE_PARTICIPANT)
        attempt = Attempt.objects.create(
            exam=self.exam,
            assessment_revision=self.revision,
            participant=temp_user,
            status=Attempt.Status.SUBMITTED,
        )
        fetched = Attempt.objects.select_related('participant').get(pk=attempt.pk)
        self.assertEqual(fetched.participant, temp_user)
        self.assertEqual(fetched.participant_id, temp_user.id)

        temp_user.delete()
        fetched.refresh_from_db()
        self.assertIsNone(fetched.participant)
        self.assertIsNone(fetched.participant_id)

    def test_sql_leaderboard_deduplication_tiebreaking_and_dashboard_rank(self):
        now = timezone.now()
        users = []
        for name in ('andi', 'budi', 'citra', 'dina'):
            u = User.objects.create_user(username=f'lb_{name}', password='Password123!')
            assign_role(u, ROLE_PARTICIPANT)
            users.append(u)
        u_andi, u_budi, u_citra, u_dina = users

        def add_scored(user, total_score: str, minutes_offset: int):
            att = Attempt.objects.create(
                exam=self.exam,
                assessment_revision=self.revision,
                participant=user,
                status=Attempt.Status.SUBMITTED,
                finished_at=now + timedelta(minutes=minutes_offset),
            )
            AttemptScore.objects.create(
                attempt=att,
                total_score=Decimal(total_score),
                max_score=Decimal('100.000'),
                percentage=Decimal(total_score),
                is_passed=True,
            )
            return att

        # Andi: two attempts (60 early, 95 later) -> best=95
        add_scored(u_andi, '60.000', 1)
        add_scored(u_andi, '95.000', 10)
        # Budi: tied at 95, finished earlier (minute 5) -> beats Andi on tie-breaker!
        add_scored(u_budi, '95.000', 5)
        # Citra: score 80
        add_scored(u_citra, '80.000', 3)
        # Dina: score 70
        add_scored(u_dina, '70.000', 2)

        # Leaderboard API with limit=2 returns exact top 2: Budi (#1) then Andi (#2)
        client_citra = APIClient()
        client_citra.force_authenticate(user=u_citra)
        lb_top2 = client_citra.get(f'/api/exams/{self.exam.id}/leaderboard/?limit=2')
        self.assertEqual(lb_top2.status_code, 200)
        self.assertEqual(len(lb_top2.data), 2)
        self.assertEqual([r['username'] for r in lb_top2.data], ['lb_budi', 'lb_andi'])
        self.assertEqual([r['rank'] for r in lb_top2.data], [1, 2])

        # Full leaderboard deduplicates Andi and orders Budi -> Andi -> Citra -> Dina
        lb_all = client_citra.get(f'/api/exams/{self.exam.id}/leaderboard/?limit=10')
        self.assertEqual(lb_all.status_code, 200)
        self.assertEqual(
            [r['username'] for r in lb_all.data],
            ['lb_budi', 'lb_andi', 'lb_citra', 'lb_dina'],
        )

        # Dashboard summary for Citra reports exact SQL rank #3 of 4 (percentile 50.0)
        dash = client_citra.get('/api/attempts/dashboard-summary/')
        self.assertEqual(dash.status_code, 200)
        rank_info = dash.data['kpis']['latest_rank']
        self.assertEqual(rank_info['rank'], 3)
        self.assertEqual(rank_info['total_participants'], 4)
        self.assertEqual(rank_info['percentile'], 50.0)
