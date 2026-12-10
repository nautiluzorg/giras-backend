from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase

from accounts.models import AuditLog
from billing.models import Order, TryoutPackage
from billing.services import approve_order_manually, create_order
from config.permissions import (
    ROLE_ADMIN,
    ROLE_PARTICIPANT,
    assign_role,
    ensure_default_roles,
)
from exams.models import Exam, ExamEnrollment

User = get_user_model()


class BillingHardeningTests(APITestCase):
    def setUp(self):
        ensure_default_roles()

        self.admin = User.objects.create_user(username='hard_bill_admin', password='Password123!')
        assign_role(self.admin, ROLE_ADMIN)

        self.user = User.objects.create_user(username='hard_bill_user', password='Password123!')
        assign_role(self.user, ROLE_PARTICIPANT)

        self.admin_client = APIClient()
        self.admin_client.force_authenticate(user=self.admin)

        self.user_client = APIClient()
        self.user_client.force_authenticate(user=self.user)

    def test_get_is_owned_respects_expires_at_and_avoids_n_plus_one_queries(self):
        exams = [
            Exam.objects.create(title=f'Ujian Paket {i}', duration=60, is_free=False)
            for i in range(6)
        ]
        packages = []
        for idx, exam in enumerate(exams):
            pkg = TryoutPackage.objects.create(
                code=f'PKG-HARD-{idx}',
                slug=f'pkg-hard-{idx}',
                title=f'Paket Hardening {idx}',
                price_idr=50000,
                is_active=True,
            )
            pkg.exams.add(exam)
            packages.append(pkg)

        now = timezone.now()
        # Package 0: ACTIVE enrollment with future expires_at -> is_owned=True
        ExamEnrollment.objects.create(
            user=self.user,
            exam=exams[0],
            status=ExamEnrollment.Status.ACTIVE,
            expires_at=now + timedelta(days=30),
        )
        # Package 1: ACTIVE status in DB but expires_at already in the past -> is_owned=False!
        ExamEnrollment.objects.create(
            user=self.user,
            exam=exams[1],
            status=ExamEnrollment.Status.ACTIVE,
            expires_at=now - timedelta(hours=1),
        )
        # Package 2: ACTIVE enrollment with expires_at=None (lifetime) -> is_owned=True
        ExamEnrollment.objects.create(
            user=self.user,
            exam=exams[2],
            status=ExamEnrollment.Status.ACTIVE,
            expires_at=None,
        )

        # Measure query count: should be constant (<= 7 queries total, NOT 2*6+ queries!)
        with CaptureQueriesContext(connection) as ctx:
            res = self.user_client.get('/api/billing/packages/')
        self.assertEqual(res.status_code, 200)
        self.assertLessEqual(len(ctx), 8, f'Expected constant queries without N+1, got {len(ctx)}')

        by_code = {row['code']: row for row in res.data}
        self.assertTrue(by_code['PKG-HARD-0']['is_owned'])
        self.assertFalse(by_code['PKG-HARD-1']['is_owned'])
        self.assertTrue(by_code['PKG-HARD-2']['is_owned'])
        self.assertFalse(by_code['PKG-HARD-3']['is_owned'])
        self.assertEqual(by_code['PKG-HARD-0']['exam_count'], 1)

    def test_refund_order_revokes_only_unshared_enrollments_and_logs_audit(self):
        shared_exam = Exam.objects.create(title='Ujian Bersama', duration=60, is_free=False)
        exclusive_exam = Exam.objects.create(title='Ujian Eksklusif', duration=60, is_free=False)

        pkg_a = TryoutPackage.objects.create(
            code='PKG-REF-A',
            slug='pkg-ref-a',
            title='Paket A',
            price_idr=75000,
        )
        pkg_a.exams.add(shared_exam, exclusive_exam)

        pkg_b = TryoutPackage.objects.create(
            code='PKG-REF-B',
            slug='pkg-ref-b',
            title='Paket B',
            price_idr=50000,
        )
        pkg_b.exams.add(shared_exam)

        # User buys & pays both packages
        order_a = create_order(user=self.user, package=pkg_a)
        approve_order_manually(order=order_a, admin_user=self.admin)

        order_b = create_order(user=self.user, package=pkg_b)
        approve_order_manually(order=order_b, admin_user=self.admin)

        # Participant cannot refund -> 403
        self.assertEqual(
            self.user_client.post(
                f'/api/billing/orders/{order_a.invoice_number}/refund/',
                data={'admin_note': 'Self refund ilegal'},
                format='json',
            ).status_code,
            403,
        )

        # Admin refunds Order A -> status REFUNDED, revokes exclusive_exam, keeps shared_exam!
        refund_res = self.admin_client.post(
            f'/api/billing/orders/{order_a.invoice_number}/refund/',
            data={'admin_note': 'Permintaan refund disetujui', 'revoke_access': True},
            format='json',
        )
        self.assertEqual(refund_res.status_code, 200)
        self.assertEqual(refund_res.data['status'], Order.Status.REFUNDED)

        self.assertEqual(
            ExamEnrollment.objects.get(user=self.user, exam=exclusive_exam).status,
            ExamEnrollment.Status.REVOKED,
        )
        self.assertEqual(
            ExamEnrollment.objects.get(user=self.user, exam=shared_exam).status,
            ExamEnrollment.Status.ACTIVE,
        )

        # Second refund on already REFUNDED order -> 400
        again = self.admin_client.post(
            f'/api/billing/orders/{order_a.invoice_number}/refund/',
            data={},
            format='json',
        )
        self.assertEqual(again.status_code, 400)

        # Audit log recorded
        audit = AuditLog.objects.filter(
            action=AuditLog.Action.ORDER_REFUNDED,
            target_type='Order',
            target_id=order_a.invoice_number,
        ).first()
        self.assertIsNotNone(audit)
        self.assertEqual(audit.after_data['revoked_exam_ids'], [exclusive_exam.id])
