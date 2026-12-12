from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.utils import timezone
from rest_framework.test import APITestCase

from attempts.models import AttemptSectionProgress
from exams.models import Exam, ExamVisibility
from exams.services import create_draft_revision, publish_assessment_revision
from organizations.models import Organization, OrganizationMember
from questions.models import Question
from questions.services.authoring import create_manual_question
from questions.services.review import (
    publish_question_version,
    review_question_version,
    submit_version_for_review,
)

User = get_user_model()


class AdvancedCBTFeaturesTests(APITestCase):
    def setUp(self):
        self.admin_group, _ = Group.objects.get_or_create(name='Admin')
        self.participant_group, _ = Group.objects.get_or_create(name='Participant')

        self.admin = User.objects.create_user(
            username='cbt42_admin',
            email='cbt42_admin@example.com',
            password='Password123!',
            is_staff=True,
        )
        self.admin.groups.add(self.admin_group)

        self.student1 = User.objects.create_user(
            username='cbt42_s1',
            email='cbt42_s1@example.com',
            password='Password123!',
        )
        self.student1.groups.add(self.participant_group)

        self.student2 = User.objects.create_user(
            username='cbt42_s2',
            email='cbt42_s2@example.com',
            password='Password123!',
        )
        self.student2.groups.add(self.participant_group)

        self.qv1 = self._publish_question('Listening Q1', 'Correct 1', 'Wrong 1')
        self.qv2 = self._publish_question('Reading Q1', 'Correct 2', 'Wrong 2')

    def _publish_question(self, text: str, correct: str, wrong: str):
        qv = create_manual_question(
            {
                'question_text': text,
                'question_type': Question.QuestionType.SINGLE_CHOICE,
                'difficulty': Question.Difficulty.MEDIUM,
                'options': [
                    {'option_text': correct, 'is_correct': True},
                    {'option_text': wrong, 'is_correct': False},
                ],
            },
            author=self.admin,
        )
        submit_version_for_review(qv, actor=self.admin)
        review_question_version(qv, reviewer=self.admin, decision='APPROVED', comments='OK')
        publish_question_version(qv, actor=self.admin)
        return qv

    def test_linear_locked_section_navigation_server_timer_and_scaled_score(self):
        exam = Exam.objects.create(
            title='TOEFL Prediction Simulation',
            instructions='Kerjakan Listening terlebih dahulu sebelum Structure & Reading.',
            duration=60,
            is_active=True,
            is_free=True,
            passing_score=Decimal('1.000'),
            navigation_mode=Exam.NavigationMode.LINEAR_LOCKED_SECTION,
            scaling_config={
                'method': 'LINEAR_RANGE',
                'min_scale': 310,
                'max_scale': 677,
                'round_to_int': True,
                'label': 'Skor Prediksi (310–677)',
            },
        )
        rev = create_draft_revision(exam, created_by=self.admin)
        publish_assessment_revision(
            rev,
            section_specs=[
                {'code': 'LISTENING', 'name': 'Listening', 'duration_minutes': 20},
                {'code': 'READING', 'name': 'Reading', 'duration_minutes': 30},
            ],
            item_specs=[
                {'question_version': self.qv1, 'section_code': 'LISTENING', 'weight': '1'},
                {'question_version': self.qv2, 'section_code': 'READING', 'weight': '1'},
            ],
        )

        sections = list(rev.sections.order_by('section_order'))
        items = list(rev.items.select_related('section').prefetch_related('options').order_by('question_order'))
        sec1, sec2 = sections[0], sections[1]
        item1, item2 = items[0], items[1]
        opt1_correct = next(o for o in item1.options.all() if o.is_correct_snapshot)
        opt2_wrong = next(o for o in item2.options.all() if not o.is_correct_snapshot)

        # Start attempt -> Section 1 ACTIVE, Section 2 LOCKED
        self.client.force_authenticate(self.student1)
        start_res = self.client.post(f'/api/attempts/exams/{exam.id}/start/', {}, format='json')
        self.assertEqual(start_res.status_code, 201, start_res.data)
        attempt_id = start_res.data['id']
        self.assertEqual(start_res.data['navigation_mode'], Exam.NavigationMode.LINEAR_LOCKED_SECTION)
        self.assertEqual(start_res.data['active_section_id'], sec1.id)
        self.assertEqual(start_res.data['section_progress'][0]['status'], 'ACTIVE')
        self.assertEqual(start_res.data['section_progress'][1]['status'], 'LOCKED')
        self.assertIn('Listening', start_res.data['instructions'])

        # Cannot answer item in LOCKED section 2
        locked_save = self.client.put(
            f'/api/attempts/{attempt_id}/responses/',
            {'item_id': item2.id, 'selected_option_id': opt2_wrong.id},
            format='json',
        )
        self.assertEqual(locked_save.status_code, 409)

        # Answer item in ACTIVE section 1 -> OK
        ok_save = self.client.put(
            f'/api/attempts/{attempt_id}/responses/',
            {'item_id': item1.id, 'selected_option_id': opt1_correct.id},
            format='json',
        )
        self.assertEqual(ok_save.status_code, 200)

        # Advance section 1 -> section 1 COMPLETED, section 2 ACTIVE
        adv_res = self.client.post(f'/api/attempts/{attempt_id}/sections/{sec1.id}/advance/')
        self.assertEqual(adv_res.status_code, 200, adv_res.data)
        self.assertEqual(adv_res.data['active_section_id'], sec2.id)
        self.assertFalse(adv_res.data['all_sections_completed'])

        # Trying to modify COMPLETED section 1 is now blocked (409)
        back_save = self.client.put(
            f'/api/attempts/{attempt_id}/responses/',
            {'item_id': item1.id, 'selected_option_id': opt1_correct.id},
            format='json',
        )
        self.assertEqual(back_save.status_code, 409)

        # Answer item in newly ACTIVE section 2 -> OK
        s2_save = self.client.put(
            f'/api/attempts/{attempt_id}/responses/',
            {'item_id': item2.id, 'selected_option_id': opt2_wrong.id},
            format='json',
        )
        self.assertEqual(s2_save.status_code, 200)

        # Submit -> 1/2 correct (50%) -> scaled_score = round(310 + 0.5*(677-310)) = 494
        sub_res = self.client.post(f'/api/attempts/{attempt_id}/submit/')
        self.assertEqual(sub_res.status_code, 200)
        self.assertEqual(Decimal(str(sub_res.data['score']['scaled_score'])), Decimal('494.000'))
        self.assertEqual(sub_res.data['score']['scaled_score_label'], 'Skor Prediksi (310–677)')

        # Test auto-expiry of Section 1 unlocking Section 2 for student2
        self.client.force_authenticate(self.student2)
        start2 = self.client.post(f'/api/attempts/exams/{exam.id}/start/', {}, format='json')
        self.assertEqual(start2.status_code, 201)
        attempt2_id = start2.data['id']

        AttemptSectionProgress.objects.filter(
            attempt_id=attempt2_id,
            section=sec1,
        ).update(expires_at=timezone.now() - timedelta(minutes=1))

        detail2 = self.client.get(f'/api/attempts/{attempt2_id}/')
        self.assertEqual(detail2.status_code, 200)
        self.assertEqual(detail2.data['active_section_id'], sec2.id)
        self.assertEqual(detail2.data['section_progress'][0]['status'], 'EXPIRED')
        self.assertEqual(detail2.data['section_progress'][1]['status'], 'ACTIVE')

        # Student2 submits with 0/2 -> scaled_score = 310
        sub2 = self.client.post(f'/api/attempts/{attempt2_id}/submit/')
        self.assertEqual(sub2.status_code, 200)
        self.assertEqual(Decimal(str(sub2.data['score']['scaled_score'])), Decimal('310.000'))

        # Score distribution API for global staff
        self.client.force_authenticate(self.admin)
        dist_res = self.client.get(f'/api/attempts/exams/{exam.id}/score-distribution/?bins=5')
        self.assertEqual(dist_res.status_code, 200, dist_res.data)
        self.assertEqual(dist_res.data['attempt_count'], 2)
        self.assertEqual(dist_res.data['pass_count'], 1)
        self.assertEqual(dist_res.data['pass_rate_pct'], 50.0)
        self.assertEqual(dist_res.data['mean_score'], 0.5)
        self.assertEqual(dist_res.data['median'], 0.5)
        self.assertEqual(dist_res.data['mean_scaled_score'], 402.0)
        self.assertEqual(len(dist_res.data['histogram']), 5)
        self.assertEqual(sum(b['count'] for b in dist_res.data['histogram']), 2)

    def test_scaling_config_validation_and_org_distribution_isolation(self):
        self.client.force_authenticate(self.admin)
        bad_exam = self.client.post(
            '/api/exams/',
            {
                'title': 'Bad Scale Exam',
                'duration': 30,
                'scaling_config': {'method': 'LINEAR_RANGE', 'min_scale': 500, 'max_scale': 300},
            },
            format='json',
        )
        self.assertEqual(bad_exam.status_code, 400)

        org_a = Organization.objects.create(code='DIST-A', name='Org Dist A', slug='org-dist-a')
        org_b = Organization.objects.create(code='DIST-B', name='Org Dist B', slug='org-dist-b')
        teacher_a = User.objects.create_user(username='dist_ta', password='Password123!')
        student_a = User.objects.create_user(username='dist_sa', password='Password123!')
        OrganizationMember.objects.create(organization=org_a, user=teacher_a, role=OrganizationMember.Role.TEACHER)
        OrganizationMember.objects.create(organization=org_a, user=student_a, role=OrganizationMember.Role.STUDENT)

        exam_a = Exam.objects.create(
            title='Org A Exam',
            duration=30,
            organization=org_a,
            visibility=ExamVisibility.ORG_ONLY,
        )
        exam_b = Exam.objects.create(
            title='Org B Exam',
            duration=30,
            organization=org_b,
            visibility=ExamVisibility.ORG_ONLY,
        )

        # Teacher A can inspect Org A distribution, but gets 404 on Org B exam
        self.client.force_authenticate(teacher_a)
        ok_dist = self.client.get(f'/api/organizations/{org_a.id}/exams/{exam_a.id}/score-distribution/')
        self.assertEqual(ok_dist.status_code, 200)
        self.assertEqual(ok_dist.data['attempt_count'], 0)

        idor_dist = self.client.get(f'/api/organizations/{org_a.id}/exams/{exam_b.id}/score-distribution/')
        self.assertEqual(idor_dist.status_code, 404)

        # Student A gets 403
        self.client.force_authenticate(student_a)
        forbid = self.client.get(f'/api/organizations/{org_a.id}/exams/{exam_a.id}/score-distribution/')
        self.assertEqual(forbid.status_code, 403)
