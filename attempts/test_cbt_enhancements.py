from datetime import timedelta

from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase

from attempts.models import Attempt
from config.permissions import (
    ROLE_ADMIN,
    ROLE_PARTICIPANT,
    assign_role,
    ensure_default_roles,
)
from exams.models import AssessmentSectionSnapshot, Exam, ExamSession
from exams.services import create_draft_revision
from questions.models import Question, QuestionVersion, QuestionVersionOption

User = get_user_model()


class CBTEngineEnhancementsTests(APITestCase):
    def setUp(self):
        ensure_default_roles()

        self.admin = User.objects.create_user(username='cbt_admin', password='Password123!')
        assign_role(self.admin, ROLE_ADMIN)

        self.participant = User.objects.create_user(username='cbt_peserta_1', password='Password123!')
        assign_role(self.participant, ROLE_PARTICIPANT)

        self.other_participant = User.objects.create_user(
            username='cbt_peserta_2',
            password='Password123!',
        )
        assign_role(self.other_participant, ROLE_PARTICIPANT)

        self.admin_client = APIClient()
        self.admin_client.force_authenticate(user=self.admin)

        self.participant_client = APIClient()
        self.participant_client.force_authenticate(user=self.participant)

        self.other_client = APIClient()
        self.other_client.force_authenticate(user=self.other_participant)

    def _create_mcq_version(self, exam: Exam, text: str, order: int) -> QuestionVersion:
        question = Question.objects.create(
            exam=exam,
            question_text=text,
            question_type=Question.QuestionType.SINGLE_CHOICE,
            order=order,
        )
        version = QuestionVersion.objects.create(
            question=question,
            version_number=1,
            question_text=text,
            question_type=Question.QuestionType.SINGLE_CHOICE,
            workflow_status=QuestionVersion.WorkflowStatus.PUBLISHED,
        )
        QuestionVersionOption.objects.create(
            version=version,
            option_text='Jawaban Benar',
            order=1,
            is_correct=True,
        )
        QuestionVersionOption.objects.create(
            version=version,
            option_text='Jawaban Salah',
            order=2,
            is_correct=False,
        )
        return version

    def test_persistent_marked_for_review_and_penalty_negative_marking(self):
        exam = Exam.objects.create(
            title='Simulasi Persiapan Olimpiade Penalty',
            duration=60,
            is_free=True,
        )
        v1 = self._create_mcq_version(exam, 'Soal 1: Benar (+4)', 1)
        v2 = self._create_mcq_version(exam, 'Soal 2: Salah (-1)', 2)
        v3 = self._create_mcq_version(exam, 'Soal 3: Ragu-ragu tanpa jawaban (0)', 3)
        v4 = self._create_mcq_version(exam, 'Soal 4: Override penalty item (-2)', 4)

        draft_rev = create_draft_revision(exam, created_by=self.admin)
        pub_res = self.admin_client.post(
            f'/api/exams/revisions/{draft_rev.id}/publish/',
            data={
                'sections': [
                    {
                        'code': 'MAT',
                        'name': 'Matematika Penalti',
                        'scoring_method': AssessmentSectionSnapshot.ScoringMethod.PENALTY,
                        'penalty_per_wrong': '1.000',
                    },
                ],
                'items': [
                    {'question_version_id': v1.id, 'weight': '4.000', 'section_code': 'MAT'},
                    {'question_version_id': v2.id, 'weight': '4.000', 'section_code': 'MAT'},
                    {'question_version_id': v3.id, 'weight': '4.000', 'section_code': 'MAT'},
                    {
                        'question_version_id': v4.id,
                        'weight': '4.000',
                        'penalty_per_wrong': '2.000',
                        'section_code': 'MAT',
                    },
                ],
            },
            format='json',
        )
        self.assertEqual(pub_res.status_code, 200)

        start = self.participant_client.post(
            f'/api/attempts/exams/{exam.id}/start/',
            format='json',
        )
        self.assertEqual(start.status_code, 201)
        attempt_id = start.data['id']

        items = self.participant_client.get(f'/api/attempts/{attempt_id}/questions/').data
        self.assertEqual(len(items), 4)
        self.assertEqual(items[0]['section']['scoring_method'], 'PENALTY')
        self.assertEqual(items[0]['section']['penalty_per_wrong'], '1.000')

        def opt_id(item_dict, label):
            return next(opt['id'] for opt in item_dict['options'] if opt['option_text'] == label)

        # Item 1: answer correctly + mark for review
        save1 = self.participant_client.put(
            f'/api/attempts/{attempt_id}/responses/',
            data={
                'item_id': items[0]['id'],
                'selected_option_id': opt_id(items[0], 'Jawaban Benar'),
                'is_marked_for_review': True,
            },
            format='json',
        )
        self.assertEqual(save1.status_code, 200)
        self.assertTrue(save1.data['is_marked_for_review'])

        # Legacy payload without is_marked_for_review does NOT clear review flag
        save1_legacy = self.participant_client.put(
            f'/api/attempts/{attempt_id}/responses/',
            data={
                'item_id': items[0]['id'],
                'selected_option_id': opt_id(items[0], 'Jawaban Benar'),
            },
            format='json',
        )
        self.assertEqual(save1_legacy.status_code, 200)
        self.assertTrue(save1_legacy.data['is_marked_for_review'])

        # Toggle review flag off WITHOUT sending selected_option_id preserves selected answer
        toggle_off = self.participant_client.put(
            f'/api/attempts/{attempt_id}/responses/',
            data={'item_id': items[0]['id'], 'is_marked_for_review': False},
            format='json',
        )
        self.assertEqual(toggle_off.status_code, 200)
        self.assertFalse(toggle_off.data['is_marked_for_review'])
        self.assertEqual(toggle_off.data['selected_option'], opt_id(items[0], 'Jawaban Benar'))

        # Item 2: answer wrongly (-1)
        self.participant_client.put(
            f'/api/attempts/{attempt_id}/responses/',
            data={
                'item_id': items[1]['id'],
                'selected_option_id': opt_id(items[1], 'Jawaban Salah'),
            },
            format='json',
        )

        # Item 3: ONLY marked for review without selecting an option -> 0 penalty!
        mark_only = self.participant_client.put(
            f'/api/attempts/{attempt_id}/responses/',
            data={'item_id': items[2]['id'], 'is_marked_for_review': True},
            format='json',
        )
        self.assertEqual(mark_only.status_code, 200)
        self.assertTrue(mark_only.data['is_marked_for_review'])
        self.assertIsNone(mark_only.data['selected_option'])

        # Item 4: answer wrongly with item-level override penalty (-2)
        self.participant_client.put(
            f'/api/attempts/{attempt_id}/responses/',
            data={
                'item_id': items[3]['id'],
                'selected_option_id': opt_id(items[3], 'Jawaban Salah'),
            },
            format='json',
        )

        # Reload questions (cross-device / refresh simulation) -> review flag persisted
        reloaded = self.participant_client.get(f'/api/attempts/{attempt_id}/questions/').data
        self.assertFalse(reloaded[0]['saved_response']['is_marked_for_review'])
        self.assertTrue(reloaded[2]['saved_response']['is_marked_for_review'])

        # Submit: total = +4 (item1) - 1 (item2) + 0 (item3 unanswered) - 2 (item4) = +1.000
        sub = self.participant_client.post(f'/api/attempts/{attempt_id}/submit/', format='json')
        self.assertEqual(sub.status_code, 200)
        self.assertEqual(sub.data['score']['total_score'], '1.000')
        self.assertEqual(sub.data['score']['max_score'], '16.000')
        self.assertEqual(sub.data['section_scores'][0]['total_score'], '1.000')

        # Result endpoint exposes is_marked_for_review & exact item scores
        result = self.participant_client.get(f'/api/attempts/{attempt_id}/result/').data
        self.assertEqual(result['items'][0]['score'], '4.000')
        self.assertEqual(result['items'][1]['score'], '-1.000')
        self.assertEqual(result['items'][2]['score'], '0.000')
        self.assertTrue(result['items'][2]['is_marked_for_review'])
        self.assertEqual(result['items'][3]['score'], '-2.000')

        # Negative total score clamps percentage to 0.000 (not negative %)
        start2 = self.other_client.post(f'/api/attempts/exams/{exam.id}/start/', format='json')
        self.assertEqual(start2.status_code, 201)
        attempt2_id = start2.data['id']
        items2 = self.other_client.get(f'/api/attempts/{attempt2_id}/questions/').data
        self.other_client.put(
            f'/api/attempts/{attempt2_id}/responses/',
            data={
                'item_id': items2[1]['id'],
                'selected_option_id': opt_id(items2[1], 'Jawaban Salah'),
            },
            format='json',
        )
        sub2 = self.other_client.post(f'/api/attempts/{attempt2_id}/submit/', format='json')
        self.assertEqual(sub2.status_code, 200)
        self.assertEqual(sub2.data['score']['total_score'], '-1.000')
        self.assertEqual(sub2.data['score']['percentage'], '0.000')
        self.assertEqual(sub2.data['section_scores'][0]['percentage'], '0.000')

    def test_exam_token_and_exam_session_access_controls(self):
        # Create exam with exam-level access_token via API
        exam_res = self.admin_client.post(
            '/api/exams/',
            data={
                'title': 'Tryout Bertoken Sesi',
                'duration': 45,
                'is_free': True,
                'access_token': 'GIRAS2026',
            },
            format='json',
        )
        self.assertEqual(exam_res.status_code, 201)
        exam_id = exam_res.data['id']
        self.assertTrue(exam_res.data['requires_token'])
        # Token value MUST NOT leak in GET /api/exams/<id>/
        exam_detail = self.participant_client.get(f'/api/exams/{exam_id}/')
        self.assertEqual(exam_detail.status_code, 200)
        self.assertTrue(exam_detail.data['requires_token'])
        self.assertNotIn('access_token', exam_detail.data)

        exam = Exam.objects.get(pk=exam_id)
        v1 = self._create_mcq_version(exam, 'Soal Token 1', 1)
        draft_rev = create_draft_revision(exam, created_by=self.admin)
        self.admin_client.post(
            f'/api/exams/revisions/{draft_rev.id}/publish/',
            data={'items': [{'question_version_id': v1.id}]},
            format='json',
        )

        # Missing or wrong exam token -> 403
        no_tok = self.participant_client.post(f'/api/attempts/exams/{exam_id}/start/', format='json')
        self.assertEqual(no_tok.status_code, 403)
        bad_tok = self.participant_client.post(
            f'/api/attempts/exams/{exam_id}/start/',
            data={'access_token': 'SALAH'},
            format='json',
        )
        self.assertEqual(bad_tok.status_code, 403)

        # Admin creates an OPEN ExamSession with its own token & capacity=1
        now = timezone.now()
        session_res = self.admin_client.post(
            f'/api/exams/{exam_id}/sessions/',
            data={
                'title': 'Sesi Pagi Kelas XII',
                'code': 'SESI-PAGI-01',
                'access_token': 'PAGI99',
                'starts_at': (now - timedelta(minutes=10)).isoformat(),
                'ends_at': (now + timedelta(hours=2)).isoformat(),
                'max_participants': 1,
                'session_status': ExamSession.SessionStatus.OPEN,
            },
            format='json',
        )
        self.assertEqual(session_res.status_code, 201)
        session_id = session_res.data['id']
        self.assertTrue(session_res.data['requires_token'])

        # Participant blocked from creating session -> 403
        self.assertEqual(
            self.participant_client.post(
                f'/api/exams/{exam_id}/sessions/',
                data={'title': 'Ilegal', 'code': 'ILEGAL-1'},
                format='json',
            ).status_code,
            403,
        )

        # Wrong session token -> 403
        bad_sess_tok = self.participant_client.post(
            f'/api/attempts/exams/{exam_id}/start/',
            data={'session_id': session_id, 'access_token': 'GIRAS2026'},
            format='json',
        )
        self.assertEqual(bad_sess_tok.status_code, 403)

        # Valid session token (case-insensitive) -> 201 & binds exam_session
        ok_sess = self.participant_client.post(
            f'/api/attempts/exams/{exam_id}/start/',
            data={'session_id': session_id, 'access_token': 'pagi99'},
            format='json',
        )
        self.assertEqual(ok_sess.status_code, 201)
        self.assertEqual(ok_sess.data['exam_session'], session_id)

        # Second participant blocked by max_participants=1 -> 409
        full_sess = self.other_client.post(
            f'/api/attempts/exams/{exam_id}/start/',
            data={'session_id': session_id, 'access_token': 'PAGI99'},
            format='json',
        )
        self.assertEqual(full_sess.status_code, 409)

        # Closing session blocks new entries -> 409
        close_res = self.admin_client.patch(
            f'/api/exams/sessions/{session_id}/',
            data={'session_status': ExamSession.SessionStatus.CLOSED, 'max_participants': 10},
            format='json',
        )
        self.assertEqual(close_res.status_code, 200)
        closed_attempt = self.other_client.post(
            f'/api/attempts/exams/{exam_id}/start/',
            data={'session_id': session_id, 'access_token': 'PAGI99'},
            format='json',
        )
        self.assertEqual(closed_attempt.status_code, 409)

    def test_in_progress_resume_guard_and_stale_expiration(self):
        exam = Exam.objects.create(
            title='Tryout Resume Guard',
            duration=30,
            is_free=True,
            max_attempts=1,
        )
        v1 = self._create_mcq_version(exam, 'Soal Resume 1', 1)
        draft_rev = create_draft_revision(exam, created_by=self.admin)
        self.admin_client.post(
            f'/api/exams/revisions/{draft_rev.id}/publish/',
            data={'items': [{'question_version_id': v1.id}]},
            format='json',
        )

        # First start -> 201
        first = self.participant_client.post(f'/api/attempts/exams/{exam.id}/start/', format='json')
        self.assertEqual(first.status_code, 201)
        first_id = first.data['id']

        # Duplicate start without resume_if_active -> 409 with active_attempt_id
        dup = self.participant_client.post(f'/api/attempts/exams/{exam.id}/start/', format='json')
        self.assertEqual(dup.status_code, 409)
        self.assertEqual(dup.data['active_attempt_id'], first_id)
        self.assertEqual(Attempt.objects.filter(exam=exam, participant_id=self.participant.id).count(), 1)

        # Resume with resume_if_active=True -> 200 returning the exact same attempt (even with max_attempts=1)
        resumed = self.participant_client.post(
            f'/api/attempts/exams/{exam.id}/start/',
            data={'resume_if_active': True},
            format='json',
        )
        self.assertEqual(resumed.status_code, 200)
        self.assertEqual(resumed.data['id'], first_id)
        self.assertEqual(Attempt.objects.filter(exam=exam, participant_id=self.participant.id).count(), 1)

        # If max_attempts=0 and active attempt already expired, starting auto-expires stale attempt & creates new one
        exam.max_attempts = 0
        exam.save(update_fields=['max_attempts'])
        Attempt.objects.filter(pk=first_id).update(expires_at=timezone.now() - timedelta(minutes=1))

        fresh = self.participant_client.post(f'/api/attempts/exams/{exam.id}/start/', format='json')
        self.assertEqual(fresh.status_code, 201)
        self.assertNotEqual(fresh.data['id'], first_id)
        self.assertEqual(Attempt.objects.get(pk=first_id).status, Attempt.Status.EXPIRED)
