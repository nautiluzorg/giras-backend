from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from billing.models import Order, TryoutPackage, Voucher
from config.permissions import ROLE_ADMIN, ROLE_PARTICIPANT, assign_role
from questions.models import Question, QuestionVersion

User = get_user_model()


class ServerSidePaginationTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            username='admin_page',
            email='admin_page@giras.id',
            password='password123',
        )
        assign_role(self.admin, ROLE_ADMIN)
        self.participant = User.objects.create_user(
            username='peserta_page',
            email='peserta_page@giras.id',
            password='password123',
        )
        assign_role(self.participant, ROLE_PARTICIPANT)
        self.admin_client = APIClient()
        self.admin_client.force_authenticate(user=self.admin)

    def test_question_versions_server_side_pagination_and_search(self):
        for idx in range(1, 16):
            q = Question.objects.create(
                exam=None,
                question_text=f'Soal Numerasi #{idx}' if idx <= 10 else f'Soal Verbal #{idx}',
                order=idx,
            )
            QuestionVersion.objects.create(
                question=q,
                version_number=1,
                workflow_status=QuestionVersion.WorkflowStatus.DRAFT,
                question_text=q.question_text,
            )

        page1 = self.admin_client.get('/api/questions/versions/?page=1&page_size=5')
        self.assertEqual(page1.status_code, 200)
        self.assertEqual(page1.data['count'], 15)
        self.assertEqual(page1.data['page'], 1)
        self.assertEqual(page1.data['page_size'], 5)
        self.assertEqual(page1.data['total_pages'], 3)
        self.assertEqual(len(page1.data['results']), 5)
        self.assertIsNotNone(page1.data['next'])
        self.assertIsNone(page1.data['previous'])

        page3 = self.admin_client.get('/api/questions/versions/?page=3&page_size=5')
        self.assertEqual(page3.status_code, 200)
        self.assertEqual(len(page3.data['results']), 5)
        self.assertIsNone(page3.data['next'])
        self.assertIsNotNone(page3.data['previous'])

        # Server-side search filters before pagination
        filtered = self.admin_client.get('/api/questions/versions/?search=Verbal&page=1&page_size=10')
        self.assertEqual(filtered.status_code, 200)
        self.assertEqual(filtered.data['count'], 5)
        self.assertEqual(len(filtered.data['results']), 5)

    def test_billing_orders_packages_and_vouchers_server_side_pagination(self):
        packages = []
        for idx in range(1, 8):
            packages.append(
                TryoutPackage.objects.create(
                    code=f'PKG-P{idx}',
                    slug=f'pkg-p{idx}',
                    title=f'Paket CPNS Batch {idx}',
                    price_idr=50000,
                )
            )
        for idx in range(1, 13):
            Voucher.objects.create(
                code=f'SEKOLAH{idx:03d}',
                discount_type=Voucher.DiscountType.FREE_ACCESS,
                discount_value=100,
                package=packages[0],
                description=f'Kode Sekolah #{idx}',
            )
        for idx in range(1, 9):
            Order.objects.create(
                invoice_number=f'INV-PAGE-{idx:03d}',
                user=self.participant,
                package=packages[0],
                subtotal_idr=50000,
                discount_idr=0,
                total_idr=50000,
                status=Order.Status.PENDING_PAYMENT,
            )

        pkg_res = self.admin_client.get('/api/billing/admin/packages/?page=2&page_size=3')
        self.assertEqual(pkg_res.status_code, 200)
        self.assertEqual(pkg_res.data['count'], 7)
        self.assertEqual(pkg_res.data['total_pages'], 3)
        self.assertEqual(len(pkg_res.data['results']), 3)

        voucher_res = self.admin_client.get('/api/billing/admin/vouchers/?page=2&page_size=5')
        self.assertEqual(voucher_res.status_code, 200)
        self.assertEqual(voucher_res.data['count'], 12)
        self.assertEqual(len(voucher_res.data['results']), 5)

        voucher_search = self.admin_client.get('/api/billing/admin/vouchers/?search=SEKOLAH012')
        self.assertEqual(voucher_search.status_code, 200)
        self.assertEqual(voucher_search.data['count'], 1)

        orders_res = self.admin_client.get('/api/billing/orders/?scope=all&page=1&page_size=4&search=INV-PAGE-00')
        self.assertEqual(orders_res.status_code, 200)
        self.assertEqual(orders_res.data['count'], 8)
        self.assertEqual(orders_res.data['total_pages'], 2)
        self.assertEqual(len(orders_res.data['results']), 4)
