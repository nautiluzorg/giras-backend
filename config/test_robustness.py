from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from billing.models import TryoutPackage, Voucher
from exams.models import AssessmentRevision, Exam
from exams.services import publish_assessment_revision
from questions.models import Question, QuestionVersion, QuestionVersionOption

User = get_user_model()


class PlatformRobustnessAndE2ETests(TestCase):
    def test_request_id_header_is_attached_and_sanitized(self):
        client = APIClient()

        # Generated request ID when header absent
        res1 = client.get('/api/health/')
        self.assertEqual(res1.status_code, 200)
        self.assertTrue(res1['X-Request-ID'].startswith('req-'))

        # Echoed when valid
        res2 = client.get('/api/health/', HTTP_X_REQUEST_ID='trace-giras-001')
        self.assertEqual(res2['X-Request-ID'], 'trace-giras-001')

        # Replaced when unsafe characters sent
        res3 = client.get('/api/health/', HTTP_X_REQUEST_ID='bad header\r\nvalue')
        self.assertTrue(res3['X-Request-ID'].startswith('req-'))

    def test_logout_blacklists_refresh_token(self):
        client = APIClient()
        reg = client.post(
            '/api/auth/register/',
            data={
                'full_name': 'Peserta Logout Test',
                'email': 'logout_test@giras.id',
                'password': 'StrongPassword123!',
                'privacy_consent': True,
            },
            format='json',
        )
        self.assertEqual(reg.status_code, 201)
        access = reg.data['access']
        refresh = reg.data['refresh']

        # Default target_assessment is GENERAL (lifelong multi-level account)
        self.assertEqual(reg.data['user']['profile']['target_assessment'], 'GENERAL')

        # Logout revokes refresh token
        client.credentials(HTTP_AUTHORIZATION=f'Bearer {access}')
        logout_res = client.post('/api/auth/logout/', data={'refresh': refresh}, format='json')
        self.assertEqual(logout_res.status_code, 200)

        # Refreshing with blacklisted token must fail with 401
        refresh_res = APIClient().post(
            '/api/auth/token/refresh/',
            data={'refresh': refresh},
            format='json',
        )
        self.assertEqual(refresh_res.status_code, 401)

    def test_e2e_register_redeem_attempt_submit_and_live_dashboard_summary(self):
        # 1. Prepare published exam + paid package + 100% school code
        exam = Exam.objects.create(title='Tryout E2E Nasional', duration=60, is_free=False)
        q = Question.objects.create(exam=None, question_text='Berapakah 7 x 6?', order=1)
        qv = QuestionVersion.objects.create(
            question=q,
            version_number=1,
            workflow_status=QuestionVersion.WorkflowStatus.PUBLISHED,
            question_text='Berapakah 7 x 6?',
            explanation='7 x 6 = 42',
        )
        QuestionVersionOption.objects.create(version=qv, option_text='40', order=1, is_correct=False)
        QuestionVersionOption.objects.create(version=qv, option_text='42', order=2, is_correct=True)
        revision = AssessmentRevision.objects.create(exam=exam, revision_number=1)
        publish_assessment_revision(revision, item_specs=[qv])

        pkg = TryoutPackage.objects.create(
            code='PKG-E2E',
            slug='pkg-e2e',
            title='Paket Sekolah E2E',
            price_idr=75000,
            duration_days=90,
        )
        pkg.exams.add(exam)
        Voucher.objects.create(
            code='E2EGRATIS',
            discount_type=Voucher.DiscountType.FREE_ACCESS,
            discount_value=100,
            package=pkg,
        )

        # 2. Register participant
        client = APIClient()
        reg = client.post(
            '/api/auth/register/',
            data={
                'full_name': 'Siti Rahmawati',
                'email': 'siti_e2e@giras.id',
                'password': 'StrongPassword123!',
                'privacy_consent': True,
            },
            format='json',
        )
        self.assertEqual(reg.status_code, 201)
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {reg.data['access']}")

        # 3. Redeem school access code
        redeem = client.post('/api/billing/vouchers/redeem/', data={'code': 'E2EGRATIS'}, format='json')
        self.assertEqual(redeem.status_code, 201)

        # 4. Dashboard before attempt shows 0 completed attempts & 1 active package
        dash_before = client.get('/api/attempts/dashboard-summary/')
        self.assertEqual(dash_before.status_code, 200)
        self.assertEqual(dash_before.data['kpis']['completed_attempts'], 0)
        self.assertEqual(len(dash_before.data['active_packages']), 1)
        self.assertEqual(dash_before.data['active_packages'][0]['package_title'], 'Paket Sekolah E2E')

        # 5. Start CBT attempt -> Answer correctly -> Submit
        start_res = client.post(f'/api/attempts/exams/{exam.id}/start/', {}, format='json')
        self.assertEqual(start_res.status_code, 201)
        attempt_id = start_res.data['id']

        qs_res = client.get(f'/api/attempts/{attempt_id}/questions/')
        self.assertEqual(qs_res.status_code, 200)
        item = qs_res.data[0]
        correct_opt = next(opt for opt in item['options'] if opt['option_text'] == '42')

        save_res = client.put(
            f'/api/attempts/{attempt_id}/responses/',
            data={'item_id': item['id'], 'selected_option_id': correct_opt['id']},
            format='json',
        )
        self.assertEqual(save_res.status_code, 200)

        submit_res = client.post(f'/api/attempts/{attempt_id}/submit/', {}, format='json')
        self.assertEqual(submit_res.status_code, 200)

        # 6. Dashboard after attempt shows real score, trend, rank #1, and leaderboard
        dash_after = client.get('/api/attempts/dashboard-summary/')
        self.assertEqual(dash_after.status_code, 200)
        kpis = dash_after.data['kpis']
        self.assertEqual(kpis['completed_attempts'], 1)
        self.assertEqual(kpis['average_percentage'], 100.0)
        self.assertEqual(kpis['latest_attempt']['attempt_id'], attempt_id)
        self.assertEqual(kpis['latest_rank']['rank'], 1)
        self.assertEqual(len(dash_after.data['score_trend']), 1)
        self.assertTrue(dash_after.data['latest_leaderboard']['entries'][0]['is_me'])
