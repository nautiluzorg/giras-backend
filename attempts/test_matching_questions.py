from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from config.permissions import ROLE_AUTHOR, ROLE_PARTICIPANT, assign_role
from exams.models import AssessmentSectionSnapshot, Exam
from exams.services import create_draft_revision, publish_assessment_revision
from questions.models import Competency, Question
from questions.services.authoring import (
    create_manual_question,
    create_new_question_version,
    update_question_version,
)
from questions.services.review import (
    publish_question_version,
    review_question_version,
    submit_version_for_review,
)

User = get_user_model()


class MatchingQuestionEndToEndTests(TestCase):
    def setUp(self):
        self.author = User.objects.create_user(
            username='author_match',
            email='author_match@giras.id',
            password='StrongPassword123!',
        )
        assign_role(self.author, ROLE_AUTHOR)

        self.participant = User.objects.create_user(
            username='peserta_match',
            email='peserta_match@giras.id',
            password='StrongPassword123!',
        )
        assign_role(self.participant, ROLE_PARTICIPANT)

        self.comp = Competency.objects.create(
            code='MATCH-COMP',
            name='Pemahaman Konsep Berpasangan',
        )

    def _approve_and_publish(self, qv):
        submit_version_for_review(qv, actor=self.author)
        review_question_version(
            qv,
            reviewer=self.author,
            decision='APPROVED',
            comments='Valid matching item',
            scores={
                'content_accuracy': 5,
                'answer_key_accuracy': 5,
                'academic_relevance': 5,
                'language_clarity': 5,
                'ambiguity_score': 5,
                'difficulty_alignment': 5,
            },
            reference_verified=True,
        )
        return publish_question_version(qv, actor=self.author)

    def test_matching_authoring_update_branch_and_validation(self):
        client = APIClient()
        client.force_authenticate(user=self.author)

        # Reject missing match_target
        res_bad = client.post(
            '/api/questions/',
            {
                'question_text': 'Pasangkan ibu kota negara berikut.',
                'question_type': Question.QuestionType.MATCHING,
                'options': [
                    {'option_text': 'Indonesia', 'match_target': 'Jakarta'},
                    {'option_text': 'Jepang', 'match_target': ''},
                ],
            },
            format='json',
        )
        self.assertEqual(res_bad.status_code, 400)

        # Reject < 2 pairs
        res_one = client.post(
            '/api/questions/',
            {
                'question_text': 'Pasangkan 1 saja.',
                'question_type': Question.QuestionType.MATCHING,
                'options': [{'option_text': 'Indonesia', 'match_target': 'Jakarta'}],
            },
            format='json',
        )
        self.assertEqual(res_one.status_code, 400)

        # Create valid MATCHING question via API
        res_ok = client.post(
            '/api/questions/',
            {
                'question_text': 'Pasangkan protokol jaringan dengan port default-nya.',
                'question_type': Question.QuestionType.MATCHING,
                'difficulty': Question.Difficulty.MEDIUM,
                'explanation': 'HTTP=80, HTTPS=443, SSH=22.',
                'competency_ids': [self.comp.id],
                'options': [
                    {'option_text': 'HTTP', 'match_target': '80'},
                    {'option_text': 'HTTPS', 'match_target': '443'},
                    {'option_text': 'SSH', 'match_target': '22'},
                ],
            },
            format='json',
        )
        self.assertEqual(res_ok.status_code, 201)
        qv_id = res_ok.data['id']
        self.assertEqual(
            [o['match_target'] for o in res_ok.data['options']],
            ['80', '443', '22'],
        )

        # Update question_text without passing options -> match_target preserved (0 data loss)
        from questions.models import QuestionVersion

        qv = QuestionVersion.objects.get(pk=qv_id)
        updated = update_question_version(
            qv,
            {'question_text': 'Cocokkan protokol jaringan dengan port standar.'},
            actor=self.author,
        )
        self.assertEqual(
            [o.match_target for o in updated.options.all().order_by('order')],
            ['80', '443', '22'],
        )

        # Branch v2 -> match_target preserved
        v2 = create_new_question_version(updated.question, source_version=updated, author=self.author)
        self.assertEqual(
            [o.match_target for o in v2.options.all().order_by('order')],
            ['80', '443', '22'],
        )

    def test_matching_cbt_delivery_zero_leak_save_partial_and_exact_scoring(self):
        qv_partial = create_manual_question(
            {
                'question_text': 'Pasangkan negara dengan ibu kotanya.',
                'question_type': Question.QuestionType.MATCHING,
                'difficulty': Question.Difficulty.EASY,
                'explanation': 'ID-Jakarta, JP-Tokyo, KR-Seoul, TH-Bangkok.',
                'competency_ids': [self.comp.id],
                'options': [
                    {'option_text': 'Indonesia', 'match_target': 'Jakarta'},
                    {'option_text': 'Jepang', 'match_target': 'Tokyo'},
                    {'option_text': 'Korea Selatan', 'match_target': 'Seoul'},
                    {'option_text': 'Thailand', 'match_target': 'Bangkok'},
                ],
            },
            author=self.author,
        )
        self._approve_and_publish(qv_partial)

        qv_exact = create_manual_question(
            {
                'question_text': 'Pasangkan perintah SQL dengan fungsinya.',
                'question_type': Question.QuestionType.MATCHING,
                'difficulty': Question.Difficulty.MEDIUM,
                'explanation': 'SELECT membaca data, DELETE menghapus data.',
                'competency_ids': [self.comp.id],
                'options': [
                    {'option_text': 'SELECT', 'match_target': 'Membaca data'},
                    {'option_text': 'DELETE', 'match_target': 'Menghapus data'},
                ],
            },
            author=self.author,
        )
        self._approve_and_publish(qv_exact)

        exam = Exam.objects.create(
            title='Simulasi Ujian Menjodohkan',
            duration=30,
            is_free=True,
            show_result_immediately=True,
            show_explanation=True,
        )
        draft = create_draft_revision(exam, created_by=self.author)
        publish_assessment_revision(
            draft,
            section_specs=[
                {
                    'code': 'SEC-MATCH',
                    'name': 'Bagian Menjodohkan',
                    'scoring_method': AssessmentSectionSnapshot.ScoringMethod.PENALTY,
                    'penalty_per_wrong': '0.500',
                }
            ],
            item_specs=[
                {
                    'question_version_id': qv_partial.id,
                    'weight': '4.000',
                    'scoring_rule': 'MATCHING_PARTIAL',
                    'section_code': 'SEC-MATCH',
                },
                {
                    'question_version_id': qv_exact.id,
                    'weight': '2.000',
                    'scoring_rule': 'MATCHING_EXACT',
                    'section_code': 'SEC-MATCH',
                },
            ],
        )

        client = APIClient()
        client.force_authenticate(user=self.participant)

        res_start = client.post(
            f'/api/attempts/exams/{exam.id}/start/',
            {},
            format='json',
        )
        self.assertEqual(res_start.status_code, 201)
        attempt_id = res_start.data['id']

        # GET questions: verify zero-leak (no match_target on options) + matching_targets present
        res_qs = client.get(f'/api/attempts/{attempt_id}/questions/')
        self.assertEqual(res_qs.status_code, 200)
        self.assertEqual(len(res_qs.data), 2)

        q_partial_data = next(q for q in res_qs.data if len(q['options']) == 4)
        q_exact_data = next(q for q in res_qs.data if len(q['options']) == 2)

        for opt in q_partial_data['options']:
            self.assertNotIn('match_target', opt)
            self.assertNotIn('match_target_snapshot', opt)
        self.assertEqual(
            set(q_partial_data['matching_targets']),
            {'Jakarta', 'Tokyo', 'Seoul', 'Bangkok'},
        )

        # Reject invalid target payload
        opt_by_text = {opt['option_text']: opt['id'] for opt in q_partial_data['options']}
        res_bad_target = client.put(
            f'/api/attempts/{attempt_id}/responses/',
            {
                'item_id': q_partial_data['id'],
                'matching_answers': {str(opt_by_text['Indonesia']): 'Target Palsu'},
            },
            format='json',
        )
        self.assertEqual(res_bad_target.status_code, 400)

        # Save 2/4 correct on MATCHING_PARTIAL (weight 4 -> score 2.000)
        res_save_1 = client.put(
            f'/api/attempts/{attempt_id}/responses/',
            {
                'item_id': q_partial_data['id'],
                'matching_answers': {
                    str(opt_by_text['Indonesia']): 'Jakarta',
                    str(opt_by_text['Jepang']): 'Tokyo',
                    str(opt_by_text['Korea Selatan']): 'Bangkok',
                    str(opt_by_text['Thailand']): 'Seoul',
                },
            },
            format='json',
        )
        self.assertEqual(res_save_1.status_code, 200)
        self.assertEqual(len(res_save_1.data['matching_answers']), 4)

        # Save 0/2 correct on MATCHING_EXACT (penalty 0.500 -> score -0.500)
        exact_opts = {opt['option_text']: opt['id'] for opt in q_exact_data['options']}
        res_save_2 = client.put(
            f'/api/attempts/{attempt_id}/responses/',
            {
                'item_id': q_exact_data['id'],
                'matching_answers': {
                    str(exact_opts['SELECT']): 'Menghapus data',
                    str(exact_opts['DELETE']): 'Membaca data',
                },
            },
            format='json',
        )
        self.assertEqual(res_save_2.status_code, 200)

        # Submit attempt & verify scores
        res_sub = client.post(f'/api/attempts/{attempt_id}/submit/')
        self.assertEqual(res_sub.status_code, 200)
        self.assertEqual(Decimal(res_sub.data['score']['total_score']), Decimal('1.500'))
        self.assertEqual(Decimal(res_sub.data['score']['max_score']), Decimal('6.000'))
        self.assertEqual(Decimal(res_sub.data['score']['percentage']), Decimal('25.00'))

        # Result view exposes matching_answers, correct_matching_pairs & diagnostics
        res_result = client.get(f'/api/attempts/{attempt_id}/result/')
        self.assertEqual(res_result.status_code, 200)
        items_by_id = {it['item_id']: it for it in res_result.data['items']}
        self.assertEqual(Decimal(items_by_id[q_partial_data['id']]['score']), Decimal('2.000'))
        self.assertEqual(len(items_by_id[q_partial_data['id']]['correct_matching_pairs']), 4)
        self.assertEqual(Decimal(items_by_id[q_exact_data['id']]['score']), Decimal('-0.500'))
        self.assertEqual(res_result.data['competency_diagnostics'][0]['answered_items'], 2)
