import hashlib
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import override_settings
from rest_framework.test import APIClient, APITestCase

from config.permissions import ROLE_ADMIN, ROLE_PARTICIPANT, assign_role, ensure_default_roles
from exams.models import Exam, ExamEnrollment
from exams.services import create_draft_revision, publish_assessment_revision
from questions.models import AssessmentCategory, Question, QuestionVersion, QuestionVersionOption

from .models import Order, PaymentWebhookEvent, TryoutPackage, Voucher

User = get_user_model()


class BillingAndVoucherFlowTests(APITestCase):
    def setUp(self):
        ensure_default_roles()
        self.admin = User.objects.create_user(username='billing_admin', email='admin@giras.id', password='password123')
        assign_role(self.admin, ROLE_ADMIN)

        self.participant = User.objects.create_user(
            username='billing_peserta',
            email='peserta@giras.id',
            password='password123',
        )
        assign_role(self.participant, ROLE_PARTICIPANT)

        self.category = AssessmentCategory.objects.create(code='CPNS-BILL', name='CPNS Billing Test')

        # Paid exam requiring enrollment
        self.paid_exam = Exam.objects.create(
            title='Tryout SKD Premium',
            category=self.category,
            duration=60,
            is_active=True,
            is_free=False,
        )
        q = Question.objects.create(exam=None, question_text='1 + 1 = ?', order=1)
        v = QuestionVersion.objects.create(
            question=q,
            version_number=1,
            workflow_status=QuestionVersion.WorkflowStatus.PUBLISHED,
            question_text='1 + 1 = ?',
        )
        QuestionVersionOption.objects.create(version=v, option_text='2', order=1, is_correct=True)
        QuestionVersionOption.objects.create(version=v, option_text='3', order=2, is_correct=False)
        publish_assessment_revision(
            create_draft_revision(self.paid_exam, created_by=self.admin),
            item_specs=[{'question_version': v, 'weight': Decimal('5.000')}],
        )

        self.free_package = TryoutPackage.objects.create(
            code='FREE-1',
            slug='free-starter',
            title='Starter Gratis',
            category=self.category,
            price_idr=0,
            duration_days=0,
            is_active=True,
        )
        self.free_package.exams.add(self.paid_exam)

        self.paid_package = TryoutPackage.objects.create(
            code='CPNS-PRO',
            slug='cpns-pro-2026',
            title='CPNS Pro 2026',
            category=self.category,
            price_idr=100000,
            original_price_idr=150000,
            duration_days=180,
            is_active=True,
        )
        self.paid_package.exams.add(self.paid_exam)

        self.discount_voucher = Voucher.objects.create(
            code='DISKON50',
            description='Diskon 50%',
            discount_type=Voucher.DiscountType.PERCENT,
            discount_value=50,
            max_uses=1,
            is_active=True,
        )
        self.school_voucher = Voucher.objects.create(
            code='SMAN1FREE',
            description='Kode akses sekolah gratis',
            discount_type=Voucher.DiscountType.FREE_ACCESS,
            discount_value=100,
            package=self.paid_package,
            max_uses=5,
            is_active=True,
        )

        self.client = APIClient()
        self.admin_client = APIClient()
        self.admin_client.force_authenticate(user=self.admin)

    def test_public_catalog_lists_active_packages(self):
        res = self.client.get('/api/billing/packages/')
        self.assertEqual(res.status_code, 200)
        codes = [item['code'] for item in res.data]
        self.assertIn('FREE-1', codes)
        self.assertIn('CPNS-PRO', codes)

        paid_only = self.client.get('/api/billing/packages/?pricing=paid')
        self.assertEqual(paid_only.status_code, 200)
        self.assertEqual([item['code'] for item in paid_only.data], ['CPNS-PRO'])

    def test_free_package_claim_activates_immediately_and_enrolls_exam(self):
        self.client.force_authenticate(user=self.participant)
        res = self.client.post(
            '/api/billing/orders/',
            data={'package_id': self.free_package.id},
            format='json',
        )
        self.assertEqual(res.status_code, 201)
        self.assertEqual(res.data['status'], Order.Status.PAID)
        self.assertEqual(res.data['total_idr'], 0)
        self.assertEqual(res.data['payment_provider'], Order.PaymentProvider.FREE)
        self.assertTrue(
            ExamEnrollment.objects.filter(
                user=self.participant,
                exam=self.paid_exam,
                status=ExamEnrollment.Status.ACTIVE,
            ).exists()
        )

    def test_manual_checkout_voucher_confirm_transfer_and_admin_approval_unlocks_paid_exam(self):
        self.client.force_authenticate(user=self.participant)

        # Before purchasing, starting paid exam should be rejected (403)
        start_before = self.client.post(f'/api/attempts/exams/{self.paid_exam.id}/start/')
        self.assertEqual(start_before.status_code, 403)

        # Preview voucher discount
        preview = self.client.post(
            '/api/billing/vouchers/validate/',
            data={'code': 'diskon50', 'package_id': self.paid_package.id},
            format='json',
        )
        self.assertEqual(preview.status_code, 200)
        self.assertEqual(preview.data['discount_idr'], 50000)
        self.assertEqual(preview.data['total_idr'], 50000)

        # Create manual transfer order with voucher
        order_res = self.client.post(
            '/api/billing/orders/',
            data={'package_id': self.paid_package.id, 'voucher_code': 'DISKON50'},
            format='json',
        )
        self.assertEqual(order_res.status_code, 201)
        invoice = order_res.data['invoice_number']
        self.assertEqual(order_res.data['status'], Order.Status.PENDING_PAYMENT)
        self.assertEqual(order_res.data['total_idr'], 50000)
        self.assertEqual(order_res.data['payment_provider'], Order.PaymentProvider.MANUAL)
        self.assertEqual(order_res.data['payment_instructions']['mode'], 'MANUAL_TRANSFER')

        # Voucher quota (max_uses=1) should now be exhausted
        second_try = self.client.post(
            '/api/billing/vouchers/validate/',
            data={'code': 'DISKON50', 'package_id': self.paid_package.id},
            format='json',
        )
        self.assertEqual(second_try.status_code, 400)

        # Participant submits transfer proof reference
        confirm_res = self.client.post(
            f'/api/billing/orders/{invoice}/confirm-transfer/',
            data={'payment_reference': 'BCA-TRF-88291', 'customer_note': 'Transfer a.n. Budi'},
            format='json',
        )
        self.assertEqual(confirm_res.status_code, 200)
        self.assertEqual(confirm_res.data['payment_reference'], 'BCA-TRF-88291')

        # Participant cannot self-approve
        forbidden_approve = self.client.post(f'/api/billing/orders/{invoice}/approve/')
        self.assertEqual(forbidden_approve.status_code, 403)

        # Admin approves manual transfer -> order PAID + exam enrollment granted!
        approve_res = self.admin_client.post(
            f'/api/billing/orders/{invoice}/approve/',
            data={'admin_note': 'Mutasi BCA cocok'},
            format='json',
        )
        self.assertEqual(approve_res.status_code, 200)
        self.assertEqual(approve_res.data['status'], Order.Status.PAID)
        self.assertEqual(approve_res.data['approved_by_username'], 'billing_admin')

        # Participant can now start the paid exam!
        start_after = self.client.post(f'/api/attempts/exams/{self.paid_exam.id}/start/')
        self.assertEqual(start_after.status_code, 201)

    def test_cancel_pending_order_restores_voucher_quota(self):
        self.client.force_authenticate(user=self.participant)
        order_res = self.client.post(
            '/api/billing/orders/',
            data={'package_id': self.paid_package.id, 'voucher_code': 'DISKON50'},
            format='json',
        )
        self.assertEqual(order_res.status_code, 201)
        invoice = order_res.data['invoice_number']

        self.discount_voucher.refresh_from_db()
        self.assertEqual(self.discount_voucher.used_count, 1)

        cancel_res = self.client.post(f'/api/billing/orders/{invoice}/cancel/')
        self.assertEqual(cancel_res.status_code, 200)
        self.assertEqual(cancel_res.data['status'], Order.Status.CANCELLED)

        self.discount_voucher.refresh_from_db()
        self.assertEqual(self.discount_voucher.used_count, 0)

    def test_school_free_access_code_redeem_flow(self):
        self.client.force_authenticate(user=self.participant)
        redeem_res = self.client.post(
            '/api/billing/vouchers/redeem/',
            data={'code': 'sman1free'},
            format='json',
        )
        self.assertEqual(redeem_res.status_code, 201)
        self.assertEqual(redeem_res.data['status'], Order.Status.PAID)
        self.assertEqual(redeem_res.data['total_idr'], 0)
        self.assertTrue(
            ExamEnrollment.objects.filter(
                user=self.participant,
                exam=self.paid_exam,
                status=ExamEnrollment.Status.ACTIVE,
            ).exists()
        )

    @override_settings(MIDTRANS_SERVER_KEY='SB-Mid-server-test-secret')
    def test_midtrans_webhook_verifies_signature_and_unlocks_access(self):
        self.client.force_authenticate(user=self.participant)
        order_res = self.client.post(
            '/api/billing/orders/',
            data={'package_id': self.paid_package.id},
            format='json',
        )
        invoice = order_res.data['invoice_number']
        gross_amount = f'{order_res.data["total_idr"]}.00'

        anon = APIClient()
        # Reject invalid signature
        bad_res = anon.post(
            '/api/billing/webhooks/midtrans/',
            data={
                'order_id': invoice,
                'status_code': '200',
                'gross_amount': gross_amount,
                'transaction_status': 'settlement',
                'signature_key': 'invalid-sig',
            },
            format='json',
        )
        self.assertEqual(bad_res.status_code, 403)

        # Valid SHA-512 signature settles order & creates ExamEnrollment
        valid_sig = hashlib.sha512(
            f'{invoice}200{gross_amount}SB-Mid-server-test-secret'.encode()
        ).hexdigest()
        ok_res = anon.post(
            '/api/billing/webhooks/midtrans/',
            data={
                'order_id': invoice,
                'transaction_id': 'midtrans-tx-991',
                'status_code': '200',
                'gross_amount': gross_amount,
                'transaction_status': 'settlement',
                'fraud_status': 'accept',
                'signature_key': valid_sig,
            },
            format='json',
        )
        self.assertEqual(ok_res.status_code, 200)
        order = Order.objects.get(invoice_number=invoice)
        self.assertEqual(order.status, Order.Status.PAID)
        self.assertEqual(order.payment_reference, 'midtrans-tx-991')
        self.assertTrue(
            ExamEnrollment.objects.filter(
                user=self.participant,
                exam=self.paid_exam,
                status=ExamEnrollment.Status.ACTIVE,
            ).exists()
        )
        self.assertEqual(PaymentWebhookEvent.objects.filter(order=order, signature_valid=True).count(), 1)
