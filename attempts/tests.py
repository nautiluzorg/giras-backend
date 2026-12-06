from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from config.permissions import ROLE_ADMIN, ROLE_PARTICIPANT, assign_role
from exams.models import AssessmentRevision, Exam
from exams.services import publish_assessment_revision
from questions.models import Question, QuestionVersion, QuestionVersionOption

User = get_user_model()

from .models import (
    AssessmentAnalysisRun,
    Attempt,
    AttemptResponse,
)
from .services import calculate_ctt_analysis, score_attempt


def _make_published_version(text, options, explanation='Pembahasan'):
    question = Question.objects.create(
        exam=None,
        question_text=text,
        order=1,
    )
    version = QuestionVersion.objects.create(
        question=question,
        version_number=1,
        workflow_status=QuestionVersion.WorkflowStatus.PUBLISHED,
        question_text=text,
        explanation=explanation,
    )
    for order, (opt_text, is_correct) in enumerate(options, start=1):
        QuestionVersionOption.objects.create(
            version=version,
            option_text=opt_text,
            order=order,
            is_correct=is_correct,
        )
    return version


class AttemptLifecycleAndScoringTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.participant = User.objects.create_user(
            username='peserta_a',
            password='password123',
        )
        assign_role(self.participant, ROLE_PARTICIPANT)
        self.other_participant = User.objects.create_user(
            username='peserta_b',
            password='password123',
        )
        assign_role(self.other_participant, ROLE_PARTICIPANT)
        self.admin = User.objects.create_user(
            username='admin_att',
            password='password123',
        )
        assign_role(self.admin, ROLE_ADMIN)
        self.client.force_authenticate(user=self.participant)

        self.exam = Exam.objects.create(
            title='Revision test exam',
            duration=60,
        )
        self.v1 = _make_published_version(
            '2 + 2 = ?',
            [('4', True), ('5', False)],
            explanation='2 + 2 sama dengan 4',
        )
        self.v2 = _make_published_version(
            '3 x 3 = ?',
            [('6', False), ('9', True)],
            explanation='3 x 3 sama dengan 9',
        )
        draft_revision = AssessmentRevision.objects.create(
            exam=self.exam,
            revision_number=1,
        )
        self.revision = publish_assessment_revision(
            draft_revision,
            item_specs=[
                {'question_version': self.v1, 'weight': Decimal('2.000')},
                {'question_version': self.v2, 'weight': Decimal('1.000')},
            ],
        )

    def test_start_attempt_returns_409_when_no_published_revision_exists(self):
        unpublished_exam = Exam.objects.create(title='Draft only exam', duration=30)
        AssessmentRevision.objects.create(
            exam=unpublished_exam,
            revision_number=1,
            status=AssessmentRevision.Status.DRAFT,
        )

        response = self.client.post(
            f'/api/attempts/exams/{unpublished_exam.id}/start/',
            format='json',
        )

        self.assertEqual(response.status_code, 409)
        self.assertEqual(Attempt.objects.filter(exam=unpublished_exam).count(), 0)

    def test_start_attempt_assigns_published_revision_and_expires_at(self):
        response = self.client.post(
            f'/api/attempts/exams/{self.exam.id}/start/',
            data={'participant_id': 999999},  # non-admin cannot spoof participant_id
            format='json',
        )

        self.assertEqual(response.status_code, 201)
        attempt = Attempt.objects.get(id=response.data['id'])
        self.assertEqual(attempt.assessment_revision_id, self.revision.id)
        self.assertEqual(attempt.participant_id, self.participant.id)
        self.assertEqual(response.data['assessment_revision'], self.revision.id)
        self.assertIsNotNone(attempt.expires_at)
        self.assertEqual(
            attempt.expires_at - attempt.started_at,
            timedelta(minutes=self.exam.duration),
        )

    def test_participant_cannot_access_another_participants_attempt(self):
        start_res = self.client.post(
            f'/api/attempts/exams/{self.exam.id}/start/',
            format='json',
        )
        attempt_id = start_res.data['id']

        other_client = APIClient()
        other_client.force_authenticate(user=self.other_participant)
        self.assertEqual(other_client.get(f'/api/attempts/{attempt_id}/').status_code, 403)
        self.assertEqual(other_client.get(f'/api/attempts/{attempt_id}/questions/').status_code, 403)
        self.assertEqual(
            other_client.post(
                f'/api/attempts/{attempt_id}/responses/',
                data={'item_id': 1},
                format='json',
            ).status_code,
            403,
        )
        self.assertEqual(other_client.post(f'/api/attempts/{attempt_id}/submit/').status_code, 403)
        self.assertEqual(other_client.get(f'/api/attempts/{attempt_id}/result/').status_code, 403)

        # Admin can still inspect any attempt
        admin_client = APIClient()
        admin_client.force_authenticate(user=self.admin)
        self.assertEqual(admin_client.get(f'/api/attempts/{attempt_id}/').status_code, 200)

    def test_score_uses_immutable_option_snapshot_even_if_source_changes(self):
        item1 = self.revision.items.get(question_order=1)
        option_correct = item1.options.get(option_order=1)

        # Flip answer key on the source version after publish
        source_opt = self.v1.options.get(order=1)
        source_opt.is_correct = False
        source_opt.save(update_fields=['is_correct'])

        attempt = Attempt.objects.create(
            exam=self.exam,
            assessment_revision=self.revision,
            status=Attempt.Status.SUBMITTED,
        )
        AttemptResponse.objects.create(
            attempt=attempt,
            item=item1,
            selected_option=option_correct,
        )

        score = score_attempt(attempt)

        self.assertEqual(score.total_score, Decimal('2.000'))
        self.assertEqual(score.max_score, Decimal('3.000'))
        self.assertEqual(score.percentage, Decimal('66.667'))

    def test_full_participant_exam_flow_end_to_end(self):
        # 1. Start attempt
        start_res = self.client.post(
            f'/api/attempts/exams/{self.exam.id}/start/',
            data={'participant_id': 77},
            format='json',
        )
        self.assertEqual(start_res.status_code, 201)
        attempt_id = start_res.data['id']

        # 2. Fetch questions from snapshot (must not leak keys/explanations)
        questions_res = self.client.get(f'/api/attempts/{attempt_id}/questions/')
        self.assertEqual(questions_res.status_code, 200)
        self.assertEqual(len(questions_res.data), 2)
        q1, q2 = questions_res.data
        self.assertIsNone(q1['saved_response'])
        for option in q1['options']:
            self.assertNotIn('is_correct', option)
            self.assertNotIn('is_correct_snapshot', option)

        # 3. Result is blocked while IN_PROGRESS
        early_result = self.client.get(f'/api/attempts/{attempt_id}/result/')
        self.assertEqual(early_result.status_code, 409)

        # 4. Save answers (and overwrite an answer)
        wrong_opt_q1 = q1['options'][1]['id']
        correct_opt_q1 = q1['options'][0]['id']
        correct_opt_q2 = q2['options'][1]['id']

        save1 = self.client.post(
            f'/api/attempts/{attempt_id}/responses/',
            data={'item_id': q1['id'], 'selected_option_id': wrong_opt_q1},
            format='json',
        )
        self.assertEqual(save1.status_code, 200)
        self.assertNotIn('is_correct', save1.data)
        self.assertNotIn('score', save1.data)

        # Update answer for q1 to correct option
        save1_update = self.client.put(
            f'/api/attempts/{attempt_id}/responses/',
            data={'item_id': q1['id'], 'selected_option_id': correct_opt_q1},
            format='json',
        )
        self.assertEqual(save1_update.status_code, 200)
        self.assertEqual(save1_update.data['selected_option'], correct_opt_q1)

        # Reject option belonging to another item
        invalid_opt = self.client.post(
            f'/api/attempts/{attempt_id}/responses/',
            data={'item_id': q2['id'], 'selected_option_id': correct_opt_q1},
            format='json',
        )
        self.assertEqual(invalid_opt.status_code, 400)

        # Save valid answer for q2
        save2 = self.client.post(
            f'/api/attempts/{attempt_id}/responses/',
            data={'item_id': q2['id'], 'selected_option_id': correct_opt_q2},
            format='json',
        )
        self.assertEqual(save2.status_code, 200)

        # Questions endpoint now reflects saved_response
        refreshed_q = self.client.get(f'/api/attempts/{attempt_id}/questions/')
        self.assertEqual(
            refreshed_q.data[0]['saved_response']['selected_option_id'],
            correct_opt_q1,
        )

        # 5. Submit attempt
        submit_res = self.client.post(f'/api/attempts/{attempt_id}/submit/', format='json')
        self.assertEqual(submit_res.status_code, 200)
        self.assertEqual(submit_res.data['attempt']['status'], Attempt.Status.SUBMITTED)
        self.assertEqual(submit_res.data['score']['total_score'], '3.000')
        self.assertEqual(submit_res.data['score']['max_score'], '3.000')
        self.assertEqual(submit_res.data['score']['percentage'], '100.000')

        # Double submit and saving after submit must return 409 Conflict
        double_submit = self.client.post(f'/api/attempts/{attempt_id}/submit/', format='json')
        self.assertEqual(double_submit.status_code, 409)
        late_save = self.client.post(
            f'/api/attempts/{attempt_id}/responses/',
            data={'item_id': q1['id'], 'selected_option_id': wrong_opt_q1},
            format='json',
        )
        self.assertEqual(late_save.status_code, 409)

        # 6. Fetch result breakdown
        result_res = self.client.get(f'/api/attempts/{attempt_id}/result/')
        self.assertEqual(result_res.status_code, 200)
        self.assertEqual(len(result_res.data['items']), 2)
        self.assertTrue(result_res.data['items'][0]['is_correct'])
        self.assertEqual(result_res.data['items'][0]['explanation'], '2 + 2 sama dengan 4')

    def test_expired_attempt_blocks_saving_and_persists_expired_status(self):
        start_res = self.client.post(
            f'/api/attempts/exams/{self.exam.id}/start/',
            format='json',
        )
        attempt = Attempt.objects.get(id=start_res.data['id'])
        item1 = self.revision.items.get(question_order=1)
        correct_opt = item1.options.get(option_order=1)

        # Save one answer before expiry
        self.client.post(
            f'/api/attempts/{attempt.id}/responses/',
            data={'item_id': item1.id, 'selected_option_id': correct_opt.id},
            format='json',
        )

        # Force expiration
        Attempt.objects.filter(pk=attempt.pk).update(
            expires_at=timezone.now() - timedelta(seconds=10),
        )

        save_after_expiry = self.client.post(
            f'/api/attempts/{attempt.id}/responses/',
            data={'item_id': item1.id, 'selected_option_id': correct_opt.id},
            format='json',
        )
        self.assertEqual(save_after_expiry.status_code, 409)

        # Status EXPIRED and score must be persisted (not rolled back!)
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, Attempt.Status.EXPIRED)
        self.assertEqual(attempt.score_summary.total_score, Decimal('2.000'))

        result_res = self.client.get(f'/api/attempts/{attempt.id}/result/')
        self.assertEqual(result_res.status_code, 200)
        self.assertEqual(result_res.data['attempt']['status'], Attempt.Status.EXPIRED)

    def test_ctt_analysis_completes_and_persists_failed_status_on_error(self):
        # Failure path: no submitted attempts -> FAILED with error_message persisted
        empty_run = AssessmentAnalysisRun.objects.create(revision=self.revision)
        with self.assertRaises(ValueError):
            calculate_ctt_analysis(empty_run)
        empty_run.refresh_from_db()
        self.assertEqual(empty_run.status, AssessmentAnalysisRun.Status.FAILED)
        self.assertTrue(empty_run.error_message)

        # Happy path: 3 submitted attempts with variance
        item1 = self.revision.items.get(question_order=1)
        item2 = self.revision.items.get(question_order=2)
        item1_correct, item1_wrong = item1.options.get(option_order=1), item1.options.get(option_order=2)
        item2_wrong, item2_correct = item2.options.get(option_order=1), item2.options.get(option_order=2)

        patterns = [
            (item1_correct, item2_correct),
            (item1_correct, item2_wrong),
            (item1_wrong, item2_wrong),
        ]
        submitted_attempts = []
        for opt1, opt2 in patterns:
            att = Attempt.objects.create(
                exam=self.exam,
                assessment_revision=self.revision,
                status=Attempt.Status.SUBMITTED,
            )
            AttemptResponse.objects.create(attempt=att, item=item1, selected_option=opt1)
            AttemptResponse.objects.create(attempt=att, item=item2, selected_option=opt2)
            score_attempt(att)
            submitted_attempts.append(att)

        run = AssessmentAnalysisRun.objects.create(revision=self.revision)
        run.attempts.set(submitted_attempts)

        calculate_ctt_analysis(run)
        run.refresh_from_db()

        self.assertEqual(run.status, AssessmentAnalysisRun.Status.COMPLETED)
        self.assertEqual(run.sample_size, 3)
        self.assertIsNotNone(run.completed_at)
        self.assertEqual(run.item_statistics.count(), 2)
        self.assertEqual(run.distractor_statistics.count(), 4)
        self.assertEqual(run.reliability.method, 'KR-20')
        self.assertIsNotNone(run.reliability.coefficient)

        stat1 = run.item_statistics.get(item=item1)
        self.assertEqual(stat1.valid_responses, 3)
        self.assertEqual(stat1.correct_responses, 2)
        self.assertEqual(stat1.facility_index, Decimal('0.66667'))
