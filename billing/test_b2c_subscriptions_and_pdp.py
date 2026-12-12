from datetime import timedelta
from io import StringIO

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone
from rest_framework.test import APITestCase

from accounts.models import AuditLog
from attempts.models import Attempt, AttemptProctoringEvent
from billing.models import PaymentWebhookEvent, TryoutPackage, UserSubscription
from exams.models import Exam, ExamVisibility
from exams.services import create_draft_revision, publish_assessment_revision
from organizations.models import Organization
from questions.models import Question
from questions.services.authoring import create_manual_question
from questions.services.review import (
    publish_question_version,
    review_question_version,
    submit_version_for_review,
)

User = get_user_model()


class B2CSubscriptionAndUUPDPTests(APITestCase):
    def setUp(self):
        self.admin_group, _ = Group.objects.get_or_create(name='Admin')
        self.participant_group, _ = Group.objects.get_or_create(name='Participant')

        self.admin = User.objects.create_user(
            username='b2c_admin',
            email='b2c_admin@example.com',
            password='Password123!',
            is_staff=True,
        )
        self.admin.groups.add(self.admin_group)

        self.student = User.objects.create_user(
            username='b2c_student',
            email='b2c_student@example.com',
            password='Password123!',
        )
        self.student.groups.add(self.participant_group)

        qv = create_manual_question(
            {
                'question_text': '2 + 2 = ?',
                'question_type': Question.QuestionType.SINGLE_CHOICE,
                'difficulty': Question.Difficulty.EASY,
                'options': [
                    {'option_text': '4', 'is_correct': True},
                    {'option_text': '5', 'is_correct': False},
                ],
            },
            author=self.admin,
        )
        submit_version_for_review(qv, actor=self.admin)
        review_question_version(qv, reviewer=self.admin, decision='APPROVED', comments='OK')
        publish_question_version(qv, actor=self.admin)

        self.paid_exam = Exam.objects.create(
            title='Paket Premium TOEFL Preparation',
            duration=30,
            is_active=True,
            is_free=False,
            visibility=ExamVisibility.PUBLIC,
        )
        rev = create_draft_revision(self.paid_exam, created_by=self.admin)
        publish_assessment_revision(rev, item_specs=[qv])

        self.paid_pkg = TryoutPackage.objects.create(
            code='PKG-PREM-1',
            slug='pkg-prem-1',
            title='Paket Premium 1',
            price_idr=99000,
            is_active=True,
        )
        self.paid_pkg.exams.add(self.paid_exam)

    def test_b2c_subscription_checkout_activation_entitlement_and_org_isolation(self):
        self.client.force_authenticate(self.admin)
        plan_res = self.client.post(
            '/api/billing/admin/b2c-plans/',
            {
                'code': 'PRO-MONTHLY',
                'slug': 'pro-monthly',
                'name': 'GIRAS Pro Bulanan',
                'billing_cycle': 'MONTHLY',
                'duration_days': 30,
                'price_idr': 49000,
                'includes_all_public_packages': False,
                'included_package_ids': [self.paid_pkg.id],
                'highlights': ['Akses paket premium 30 hari'],
            },
            format='json',
        )
        self.assertEqual(plan_res.status_code, 201, plan_res.data)
        plan_id = plan_res.data['id']

        # Before subscribing: student cannot start paid_exam and is_owned is False
        self.client.force_authenticate(self.student)
        pkg_before = self.client.get(f'/api/billing/packages/{self.paid_pkg.slug}/')
        self.assertEqual(pkg_before.status_code, 200)
        self.assertFalse(pkg_before.data['is_owned'])

        denied = self.client.post(f'/api/attempts/exams/{self.paid_exam.id}/start/', {}, format='json')
        self.assertEqual(denied.status_code, 403)

        # Student checks out subscription -> PENDING_PAYMENT
        sub_res = self.client.post(
            '/api/billing/my-subscriptions/',
            {'plan_id': plan_id},
            format='json',
        )
        self.assertEqual(sub_res.status_code, 201, sub_res.data)
        inv = sub_res.data['invoice_number']
        self.assertEqual(sub_res.data['status'], UserSubscription.Status.PENDING_PAYMENT)

        # Student confirms transfer
        conf_res = self.client.post(
            f'/api/billing/my-subscriptions/{inv}/confirm-transfer/',
            {'payment_reference': 'TRF-BCA-9988', 'customer_note': 'Sudah transfer'},
            format='json',
        )
        self.assertEqual(conf_res.status_code, 200)

        # Admin activates subscription -> ACTIVE
        self.client.force_authenticate(self.admin)
        act_res = self.client.post(
            f'/api/billing/admin/user-subscriptions/{inv}/activate/',
            {'admin_note': 'Terverifikasi'},
            format='json',
        )
        self.assertEqual(act_res.status_code, 200, act_res.data)
        self.assertEqual(act_res.data['status'], UserSubscription.Status.ACTIVE)
        self.assertTrue(act_res.data['is_currently_active'])
        self.assertTrue(
            AuditLog.objects.filter(
                action=AuditLog.Action.USER_SUBSCRIPTION_ACTIVATED,
                target_id=inv,
            ).exists()
        )

        # Now student sees is_owned=True and can start paid_exam!
        self.client.force_authenticate(self.student)
        pkg_after = self.client.get(f'/api/billing/packages/{self.paid_pkg.slug}/')
        self.assertTrue(pkg_after.data['is_owned'])

        ok_start = self.client.post(f'/api/attempts/exams/{self.paid_exam.id}/start/', {}, format='json')
        self.assertEqual(ok_start.status_code, 201, ok_start.data)

        # Even if plan has includes_all_public_packages=True, it NEVER unlocks ORG_ONLY exams
        org = Organization.objects.create(code='SUB-ORG', name='Org Rahasia', slug='sub-org')
        org_exam = Exam.objects.create(
            title='Internal Org Exam',
            duration=20,
            organization=org,
            visibility=ExamVisibility.ORG_ONLY,
            is_free=False,
            is_active=True,
        )
        org_denied = self.client.post(f'/api/attempts/exams/{org_exam.id}/start/', {}, format='json')
        self.assertEqual(org_denied.status_code, 403)

        # Once subscription expires, is_owned returns False immediately
        UserSubscription.objects.filter(invoice_number=inv).update(
            ends_at=timezone.now() - timedelta(hours=1)
        )
        pkg_expired = self.client.get(f'/api/billing/packages/{self.paid_pkg.slug}/')
        self.assertFalse(pkg_expired.data['is_owned'])

    def test_uu_pdp_personal_data_export_and_retention_command(self):
        self.client.force_authenticate(self.student)
        export_res = self.client.get('/api/auth/me/export-data/')
        self.assertEqual(export_res.status_code, 200)
        self.assertEqual(export_res.data['account']['username'], self.student.username)
        self.assertNotIn('password', export_res.data['account'])
        self.assertIn('UU No. 27 Tahun 2022', export_res.data['export_metadata']['regulation_reference'])
        self.assertTrue(
            AuditLog.objects.filter(
                action=AuditLog.Action.PERSONAL_DATA_EXPORTED,
                actor=self.student,
            ).exists()
        )

        # Test retention command guard (--days < 30 rejected)
        with self.assertRaises(CommandError):
            call_command('purge_expired_operational_logs', days=10)

        # Create old (>200 days) & recent operational logs
        attempt = Attempt.objects.create(
            exam=self.paid_exam,
            assessment_revision=self.paid_exam.revisions.first(),
            participant=self.student,
        )
        old_event = AttemptProctoringEvent.objects.create(
            attempt=attempt,
            event_type=AttemptProctoringEvent.EventType.TAB_SWITCH,
        )
        new_event = AttemptProctoringEvent.objects.create(
            attempt=attempt,
            event_type=AttemptProctoringEvent.EventType.WINDOW_BLUR,
        )
        old_wh = PaymentWebhookEvent.objects.create(provider='MIDTRANS', payload={'old': True})
        new_wh = PaymentWebhookEvent.objects.create(provider='MIDTRANS', payload={'new': True})

        old_ts = timezone.now() - timedelta(days=200)
        AttemptProctoringEvent.objects.filter(pk=old_event.pk).update(occurred_at=old_ts)
        PaymentWebhookEvent.objects.filter(pk=old_wh.pk).update(received_at=old_ts)

        # Dry run deletes nothing
        out = StringIO()
        call_command('purge_expired_operational_logs', days=180, dry_run=True, stdout=out)
        self.assertIn('DRY-RUN', out.getvalue())
        self.assertTrue(AttemptProctoringEvent.objects.filter(pk=old_event.pk).exists())

        # Real run purges only old operational logs; recent logs & AuditLog untouched
        out2 = StringIO()
        call_command('purge_expired_operational_logs', days=180, stdout=out2)
        self.assertFalse(AttemptProctoringEvent.objects.filter(pk=old_event.pk).exists())
        self.assertTrue(AttemptProctoringEvent.objects.filter(pk=new_event.pk).exists())
        self.assertFalse(PaymentWebhookEvent.objects.filter(pk=old_wh.pk).exists())
        self.assertTrue(PaymentWebhookEvent.objects.filter(pk=new_wh.pk).exists())
        self.assertTrue(
            AuditLog.objects.filter(action=AuditLog.Action.PERSONAL_DATA_EXPORTED).exists()
        )
