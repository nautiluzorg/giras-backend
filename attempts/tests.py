from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import close_old_connections
from django.test import TestCase, TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIClient

from config.permissions import ROLE_ADMIN, ROLE_PARTICIPANT, ROLE_REVIEWER, assign_role
from exams.models import (
    AssessmentRevision,
    AssessmentSectionSnapshot,
    Exam,
    ExamEnrollment,
)
from exams.services import publish_assessment_revision
from questions.models import (
    AssessmentCategory,
    Question,
    QuestionStimulus,
    QuestionVersion,
    QuestionVersionOption,
)

from .models import (
    AssessmentAnalysisRun,
    Attempt,
    AttemptResponse,
)
from .services import AttemptStateError, calculate_ctt_analysis, score_attempt, submit_attempt

User = get_user_model()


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
        # Varying weights (2.0 and 1.0) automatically use Cronbach's Alpha
        self.assertEqual(run.reliability.method, 'CRONBACH_ALPHA')
        self.assertIsNotNone(run.reliability.coefficient)

        stat1 = run.item_statistics.get(item=item1)
        self.assertEqual(stat1.valid_responses, 3)
        self.assertEqual(stat1.correct_responses, 2)
        self.assertEqual(stat1.facility_index, Decimal('0.66667'))

        # Trigger & inspect CTT analysis via HTTP API (Admin triggers, Reviewer/Admin reads)
        admin_client = APIClient()
        admin_client.force_authenticate(user=self.admin)
        api_run = admin_client.post(
            f'/api/attempts/revisions/{self.revision.id}/analysis-runs/',
            data={},
            format='json',
        )
        self.assertEqual(api_run.status_code, 201)
        self.assertEqual(api_run.data['status'], AssessmentAnalysisRun.Status.COMPLETED)
        self.assertEqual(api_run.data['reliability']['method'], 'CRONBACH_ALPHA')

        detail_run = admin_client.get(f"/api/attempts/analysis-runs/{api_run.data['id']}/")
        self.assertEqual(detail_run.status_code, 200)
        self.assertEqual(len(detail_run.data['item_statistics']), 2)

        # Uniform-weight dichotomous revision uses KR-20
        equal_exam = Exam.objects.create(title='Equal Weight KR-20 Exam', duration=30)
        equal_rev = publish_assessment_revision(
            AssessmentRevision.objects.create(exam=equal_exam, revision_number=1),
            item_specs=[
                {'question_version': self.v1, 'weight': Decimal('1.000')},
                {'question_version': self.v2, 'weight': Decimal('1.000')},
            ],
        )
        eq_i1, eq_i2 = equal_rev.items.get(question_order=1), equal_rev.items.get(question_order=2)
        eq_o1c, eq_o1w = eq_i1.options.get(option_order=1), eq_i1.options.get(option_order=2)
        eq_o2w, eq_o2c = eq_i2.options.get(option_order=1), eq_i2.options.get(option_order=2)
        for o1, o2 in [(eq_o1c, eq_o2c), (eq_o1c, eq_o2w), (eq_o1w, eq_o2w)]:
            att = Attempt.objects.create(
                exam=equal_exam,
                assessment_revision=equal_rev,
                status=Attempt.Status.SUBMITTED,
            )
            AttemptResponse.objects.create(attempt=att, item=eq_i1, selected_option=o1)
            AttemptResponse.objects.create(attempt=att, item=eq_i2, selected_option=o2)
            score_attempt(att)
        kr20_res = admin_client.post(
            f'/api/attempts/revisions/{equal_rev.id}/analysis-runs/',
            data={},
            format='json',
        )
        self.assertEqual(kr20_res.status_code, 201)
        self.assertEqual(kr20_res.data['reliability']['method'], 'KR-20')

    def test_multiple_choice_scoring_and_essay_manual_grading_flow(self):
        mc_question = Question.objects.create(
            exam=None,
            question_text='Pilih bilangan prima:',
            order=1,
            question_type=Question.QuestionType.MULTIPLE_CHOICE,
        )
        mc_version = QuestionVersion.objects.create(
            question=mc_question,
            version_number=1,
            workflow_status=QuestionVersion.WorkflowStatus.PUBLISHED,
            question_text='Pilih bilangan prima:',
            question_type=Question.QuestionType.MULTIPLE_CHOICE,
        )
        QuestionVersionOption.objects.create(version=mc_version, option_text='2', order=1, is_correct=True)
        QuestionVersionOption.objects.create(version=mc_version, option_text='3', order=2, is_correct=True)
        QuestionVersionOption.objects.create(version=mc_version, option_text='4', order=3, is_correct=False)

        essay_question = Question.objects.create(
            exam=None,
            question_text='Jelaskan teorema Pythagoras.',
            order=2,
            question_type=Question.QuestionType.ESSAY,
        )
        essay_version = QuestionVersion.objects.create(
            question=essay_question,
            version_number=1,
            workflow_status=QuestionVersion.WorkflowStatus.PUBLISHED,
            question_text='Jelaskan teorema Pythagoras.',
            question_type=Question.QuestionType.ESSAY,
        )

        mixed_exam = Exam.objects.create(title='Mixed Exam', duration=60)
        publish_assessment_revision(
            AssessmentRevision.objects.create(exam=mixed_exam, revision_number=1),
            item_specs=[
                {
                    'question_version': mc_version,
                    'weight': Decimal('4.000'),
                    'scoring_rule': 'MULTI_SELECT_PARTIAL',
                },
                {
                    'question_version': essay_version,
                    'weight': Decimal('6.000'),
                },
            ],
        )

        start = self.client.post(f'/api/attempts/exams/{mixed_exam.id}/start/', format='json')
        attempt_id = start.data['id']
        qs = self.client.get(f'/api/attempts/{attempt_id}/questions/').data
        mc_item, essay_item = qs[0], qs[1]

        # Participant selects 1 of 2 correct options (partial credit = 2.000 / 4.000)
        opt_2 = mc_item['options'][0]['id']
        save_mc = self.client.post(
            f'/api/attempts/{attempt_id}/responses/',
            data={'item_id': mc_item['id'], 'selected_option_ids': [opt_2]},
            format='json',
        )
        self.assertEqual(save_mc.status_code, 200)
        self.assertEqual(save_mc.data['selected_option_ids'], [opt_2])

        save_essay = self.client.post(
            f'/api/attempts/{attempt_id}/responses/',
            data={'item_id': essay_item['id'], 'answer_text': 'a^2 + b^2 = c^2'},
            format='json',
        )
        self.assertEqual(save_essay.status_code, 200)
        essay_response_id = save_essay.data['id']

        # Submit -> MC partial score = 2.000, Essay = 0 pending manual grading
        sub = self.client.post(f'/api/attempts/{attempt_id}/submit/', format='json')
        self.assertEqual(sub.status_code, 200)
        self.assertEqual(sub.data['score']['total_score'], '2.000')
        self.assertEqual(sub.data['score']['max_score'], '10.000')

        # Participant cannot grade own essay (403)
        self.assertEqual(
            self.client.post(
                f'/api/attempts/{attempt_id}/responses/{essay_response_id}/grade/',
                data={'score': '6.000'},
                format='json',
            ).status_code,
            403,
        )

        # Reviewer grades essay -> score exceeds weight (7 > 6) rejected with 400
        reviewer = User.objects.create_user(username='grader1', password='password123')
        assign_role(reviewer, ROLE_REVIEWER)
        rev_client = APIClient()
        rev_client.force_authenticate(user=reviewer)
        self.assertEqual(
            rev_client.post(
                f'/api/attempts/{attempt_id}/responses/{essay_response_id}/grade/',
                data={'score': '7.000'},
                format='json',
            ).status_code,
            400,
        )

        # Valid manual grade (5.000 / 6.000) recalculates total_score = 7.000 (70%)
        grade_res = rev_client.post(
            f'/api/attempts/{attempt_id}/responses/{essay_response_id}/grade/',
            data={'score': '5.000', 'grading_notes': 'Penjelasan cukup baik'},
            format='json',
        )
        self.assertEqual(grade_res.status_code, 200)
        self.assertEqual(grade_res.data['score']['total_score'], '7.000')
        self.assertEqual(grade_res.data['score']['percentage'], '70.000')
        self.assertEqual(grade_res.data['response']['graded_by'], reviewer.id)

    def test_health_check_and_async_ctt_dispatch(self):
        anon = APIClient()
        health = anon.get('/api/health/')
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.data, {'status': 'ok', 'database': 'ok'})

        ready = anon.get('/api/health/ready/')
        self.assertEqual(ready.status_code, 200)
        self.assertEqual(ready.data['status'], 'ok')
        self.assertEqual(ready.data['database'], 'ok')
        self.assertEqual(ready.data['cache'], 'ok')
        self.assertIn('db_latency_ms', ready.data)
        self.assertIn('timezone', ready.data)

        admin_client = APIClient()
        admin_client.force_authenticate(user=self.admin)
        with patch('attempts.views.dispatch_background_task') as mock_dispatch:
            async_res = admin_client.post(
                f'/api/attempts/revisions/{self.revision.id}/analysis-runs/',
                data={'async_mode': True},
                format='json',
            )
        self.assertEqual(async_res.status_code, 202)
        self.assertEqual(async_res.data['status'], AssessmentAnalysisRun.Status.DRAFT)
        self.assertEqual(mock_dispatch.call_count, 1)

    def test_cpns_sections_tkp_option_score_passing_grade_history_and_leaderboard(self):
        cpns_cat = AssessmentCategory.objects.create(code='CPNS-TEST', name='CPNS Test')
        cpns_exam = Exam.objects.create(
            title='SKD CPNS Test',
            category=cpns_cat,
            duration=45,
        )
        v_twk = _make_published_version('TWK Q1', [('Benar', True), ('Salah', False)])
        v_tiu = _make_published_version('TIU Q1', [('Benar', True), ('Salah', False)])

        tkp_q = Question.objects.create(exam=None, question_text='TKP Q1', order=1)
        v_tkp = QuestionVersion.objects.create(
            question=tkp_q,
            version_number=1,
            workflow_status=QuestionVersion.WorkflowStatus.PUBLISHED,
            question_text='TKP Q1',
        )
        QuestionVersionOption.objects.create(
            version=v_tkp, option_text='Poin 5', order=1, is_correct=True, option_score=Decimal('5.000')
        )
        QuestionVersionOption.objects.create(
            version=v_tkp, option_text='Poin 4', order=2, is_correct=False, option_score=Decimal('4.000')
        )
        QuestionVersionOption.objects.create(
            version=v_tkp, option_text='Poin 1', order=3, is_correct=False, option_score=Decimal('1.000')
        )

        rev = AssessmentRevision.objects.create(exam=cpns_exam, revision_number=1)
        publish_assessment_revision(
            rev,
            section_specs=[
                {'code': 'TWK', 'name': 'Wawasan Kebangsaan', 'passing_score': Decimal('5.000')},
                {'code': 'TIU', 'name': 'Intelegensi Umum', 'passing_score': Decimal('5.000')},
                {
                    'code': 'TKP',
                    'name': 'Karakteristik Pribadi',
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

        # Category filter on /api/exams/
        filtered = self.client.get('/api/exams/?category=CPNS-TEST')
        self.assertEqual(filtered.status_code, 200)
        self.assertEqual([e['id'] for e in filtered.data], [cpns_exam.id])

        # Participant A passes all 3 sections: TWK=5, TIU=5, TKP=4 -> total 14, is_passed=True
        a_start = self.client.post(f'/api/attempts/exams/{cpns_exam.id}/start/', format='json')
        a_id = a_start.data['id']
        a_qs = self.client.get(f'/api/attempts/{a_id}/questions/').data
        self.assertEqual([q['section']['code'] for q in a_qs], ['TWK', 'TIU', 'TKP'])

        self.client.put(
            f'/api/attempts/{a_id}/responses/',
            data={'item_id': a_qs[0]['id'], 'selected_option_id': a_qs[0]['options'][0]['id']},
            format='json',
        )
        self.client.put(
            f'/api/attempts/{a_id}/responses/',
            data={'item_id': a_qs[1]['id'], 'selected_option_id': a_qs[1]['options'][0]['id']},
            format='json',
        )
        self.client.put(
            f'/api/attempts/{a_id}/responses/',
            data={'item_id': a_qs[2]['id'], 'selected_option_id': a_qs[2]['options'][1]['id']},
            format='json',
        )
        a_sub = self.client.post(f'/api/attempts/{a_id}/submit/', format='json')
        self.assertEqual(a_sub.status_code, 200)
        self.assertEqual(a_sub.data['score']['total_score'], '14.000')
        self.assertTrue(a_sub.data['score']['is_passed'])
        self.assertEqual(len(a_sub.data['section_scores']), 3)
        self.assertTrue(all(s['is_passed'] for s in a_sub.data['section_scores']))

        # Participant B fails TIU (TWK=5, TIU=0, TKP=5 -> total 10, is_passed=False)
        other_client = APIClient()
        other_client.force_authenticate(user=self.other_participant)
        b_start = other_client.post(f'/api/attempts/exams/{cpns_exam.id}/start/', format='json')
        b_id = b_start.data['id']
        b_qs = other_client.get(f'/api/attempts/{b_id}/questions/').data
        other_client.put(
            f'/api/attempts/{b_id}/responses/',
            data={'item_id': b_qs[0]['id'], 'selected_option_id': b_qs[0]['options'][0]['id']},
            format='json',
        )
        other_client.put(
            f'/api/attempts/{b_id}/responses/',
            data={'item_id': b_qs[1]['id'], 'selected_option_id': b_qs[1]['options'][1]['id']},
            format='json',
        )
        other_client.put(
            f'/api/attempts/{b_id}/responses/',
            data={'item_id': b_qs[2]['id'], 'selected_option_id': b_qs[2]['options'][0]['id']},
            format='json',
        )
        b_sub = other_client.post(f'/api/attempts/{b_id}/submit/', format='json')
        self.assertEqual(b_sub.data['score']['total_score'], '10.000')
        self.assertFalse(b_sub.data['score']['is_passed'])

        # Leaderboard ranks A (#1) above B (#2)
        lb = self.client.get(f'/api/exams/{cpns_exam.id}/leaderboard/')
        self.assertEqual(lb.status_code, 200)
        self.assertEqual(len(lb.data), 2)
        self.assertEqual(lb.data[0]['rank'], 1)
        self.assertEqual(lb.data[0]['username'], self.participant.username)
        self.assertEqual(lb.data[1]['rank'], 2)

        # Participant history (/api/attempts/me/)
        history = self.client.get('/api/attempts/me/')
        self.assertEqual(history.status_code, 200)
        self.assertEqual(history.data['count'], 1)
        self.assertTrue(
            any(row['id'] == a_id and row['score']['is_passed'] for row in history.data['results'])
        )

    def test_utbk_stimulus_numerical_autograde_shuffle_and_enrollment_policies(self):
        stimulus = QuestionStimulus.objects.create(
            title='Wacana PLTS',
            content='Kapasitas awal 150 MW, naik 30 MW per tahun.',
        )
        q_num = Question.objects.create(
            exam=None, question_text='Kapasitas 2027?', order=1, question_type=Question.QuestionType.NUMERICAL
        )
        v_num = QuestionVersion.objects.create(
            question=q_num,
            version_number=1,
            workflow_status=QuestionVersion.WorkflowStatus.PUBLISHED,
            question_text='Kapasitas 2027?',
            stimulus=stimulus,
            question_type=Question.QuestionType.NUMERICAL,
            expected_answer_text='210',
            numerical_tolerance=Decimal('0.05000'),
        )
        q_sa = Question.objects.create(
            exam=None, question_text='Ibu kota RI?', order=2, question_type=Question.QuestionType.SHORT_ANSWER
        )
        v_sa = QuestionVersion.objects.create(
            question=q_sa,
            version_number=1,
            workflow_status=QuestionVersion.WorkflowStatus.PUBLISHED,
            question_text='Ibu kota RI?',
            stimulus=stimulus,
            question_type=Question.QuestionType.SHORT_ANSWER,
            expected_answer_text='Jakarta|DKI Jakarta',
        )

        paid_exam = Exam.objects.create(
            title='Tryout UTBK Premium',
            duration=30,
            is_free=False,
            max_attempts=1,
            shuffle_questions=True,
            shuffle_options=True,
            show_explanation=False,
        )
        publish_assessment_revision(
            AssessmentRevision.objects.create(exam=paid_exam, revision_number=1),
            item_specs=[
                {'question_version': v_num, 'weight': Decimal('5.000')},
                {'question_version': v_sa, 'weight': Decimal('5.000')},
            ],
        )

        # Unenrolled participant gets 403
        blocked = self.client.post(f'/api/attempts/exams/{paid_exam.id}/start/', format='json')
        self.assertEqual(blocked.status_code, 403)

        # Enroll participant -> start succeeds
        ExamEnrollment.objects.create(exam=paid_exam, user=self.participant)
        started = self.client.post(f'/api/attempts/exams/{paid_exam.id}/start/', format='json')
        self.assertEqual(started.status_code, 201)
        attempt_id = started.data['id']

        # Max attempts (1) blocks second start with 409
        second = self.client.post(f'/api/attempts/exams/{paid_exam.id}/start/', format='json')
        self.assertEqual(second.status_code, 409)

        # Shuffled order is deterministic across reloads & includes stimulus
        qs_first = self.client.get(f'/api/attempts/{attempt_id}/questions/').data
        qs_second = self.client.get(f'/api/attempts/{attempt_id}/questions/').data
        self.assertEqual([q['id'] for q in qs_first], [q['id'] for q in qs_second])
        self.assertEqual(qs_first[0]['stimulus']['title'], 'Wacana PLTS')

        by_type = {q['question_type']: q for q in qs_first}
        self.client.put(
            f'/api/attempts/{attempt_id}/responses/',
            data={'item_id': by_type['NUMERICAL']['id'], 'answer_text': '210,03'},
            format='json',
        )
        self.client.put(
            f'/api/attempts/{attempt_id}/responses/',
            data={'item_id': by_type['SHORT_ANSWER']['id'], 'answer_text': 'dki jakarta'},
            format='json',
        )

        sub = self.client.post(f'/api/attempts/{attempt_id}/submit/', format='json')
        self.assertEqual(sub.status_code, 200)
        self.assertEqual(sub.data['score']['total_score'], '10.000')
        self.assertEqual(sub.data['score']['percentage'], '100.000')

        # show_explanation=False hides explanation for participant
        res = self.client.get(f'/api/attempts/{attempt_id}/result/')
        self.assertEqual(res.status_code, 200)
        self.assertTrue(all(item['explanation'] == '' for item in res.data['items']))


class AttemptConcurrencyTests(TransactionTestCase):
    def test_parallel_double_submit_allows_only_one_success(self):
        exam = Exam.objects.create(title='Concurrency Exam', duration=30)
        v1 = _make_published_version('1 + 1 = ?', [('2', True), ('3', False)])
        revision = publish_assessment_revision(
            AssessmentRevision.objects.create(exam=exam, revision_number=1),
            item_specs=[v1],
        )
        attempt = Attempt.objects.create(
            exam=exam,
            assessment_revision=revision,
            status=Attempt.Status.IN_PROGRESS,
        )
        item = revision.items.get()
        AttemptResponse.objects.create(
            attempt=attempt,
            item=item,
            selected_option=item.options.get(option_order=1),
        )

        def _submit_worker():
            close_old_connections()
            try:
                submit_attempt(attempt)
                return 'ok'
            except AttemptStateError:
                return 'conflict'
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(_submit_worker), executor.submit(_submit_worker)]
            outcomes = sorted(f.result() for f in futures)

        self.assertEqual(outcomes, ['conflict', 'ok'])
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, Attempt.Status.SUBMITTED)
        self.assertEqual(attempt.score_summary.total_score, Decimal('1.000'))
