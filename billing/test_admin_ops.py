from django.contrib.auth import get_user_model
from rest_framework.test import APIClient, APITestCase

from accounts.models import ParticipantProfile
from config.permissions import (
    ROLE_ADMIN,
    ROLE_PARTICIPANT,
    assign_role,
    ensure_default_roles,
)
from exams.models import AssessmentStatus, Exam

from .models import Order, Voucher

User = get_user_model()


class AdminBillingOpsAndAnalyticsTests(APITestCase):
    def setUp(self):
        ensure_default_roles()
        self.admin = User.objects.create_user(username='ops_admin', password='password123')
        assign_role(self.admin, ROLE_ADMIN)

        self.participant = User.objects.create_user(
            username='ops_siswa',
            email='ops@giras.id',
            password='password123',
        )
        assign_role(self.participant, ROLE_PARTICIPANT)
        ParticipantProfile.objects.create(
            user=self.participant,
            full_name='Dewi Lestari',
            target_assessment=ParticipantProfile.TargetAssessment.UTBK,
            province='DI Yogyakarta',
            city='Sleman',
            email_verified=True,
        )

        self.exam = Exam.objects.create(title='Tryout Sekolah Mitra', duration=60, is_free=False)

        self.admin_client = APIClient()
        self.admin_client.force_authenticate(user=self.admin)
        self.participant_client = APIClient()
        self.participant_client.force_authenticate(user=self.participant)

    def test_admin_package_crud_batch_voucher_generation_and_analytics(self):
        # Participant blocked from admin endpoints
        self.assertEqual(self.participant_client.get('/api/billing/admin/analytics/').status_code, 403)
        self.assertEqual(self.participant_client.get('/api/billing/admin/packages/').status_code, 403)

        # Admin creates package via API
        create_pkg = self.admin_client.post(
            '/api/billing/admin/packages/',
            data={
                'code': 'PKG-SMA-B2B',
                'slug': 'paket-sma-b2b-2026',
                'title': 'Paket Sekolah Mitra 2026',
                'price_idr': 75000,
                'duration_days': 180,
                'highlights': ['Akses 1 semester', 'Rekap kelas CSV'],
                'exam_ids': [self.exam.id],
            },
            format='json',
        )
        self.assertEqual(create_pkg.status_code, 201)
        pkg_id = create_pkg.data['id']
        self.assertEqual(create_pkg.data['exam_count'], 1)

        # Admin updates price via PATCH
        patch_pkg = self.admin_client.patch(
            f'/api/billing/admin/packages/{pkg_id}/',
            data={'price_idr': 65000, 'badge': 'MITRA SEKOLAH'},
            format='json',
        )
        self.assertEqual(patch_pkg.status_code, 200)
        self.assertEqual(patch_pkg.data['price_idr'], 65000)

        # Admin generates 5 unique FREE_ACCESS school codes in 1 batch
        batch_res = self.admin_client.post(
            '/api/billing/admin/vouchers/batch/',
            data={
                'prefix': 'SMAN1YOGYA',
                'quantity': 5,
                'discount_type': Voucher.DiscountType.FREE_ACCESS,
                'package_id': pkg_id,
                'max_uses_per_code': 1,
                'description': 'Batch SMAN 1 Yogyakarta',
            },
            format='json',
        )
        self.assertEqual(batch_res.status_code, 201)
        self.assertEqual(batch_res.data['created_count'], 5)
        first_code = batch_res.data['vouchers'][0]['code']
        self.assertTrue(first_code.startswith('SMAN1YOGYA-'))

        # Participant redeems one generated school code -> instant PAID order
        redeem = self.participant_client.post(
            '/api/billing/vouchers/redeem/',
            data={'code': first_code},
            format='json',
        )
        self.assertEqual(redeem.status_code, 201)
        self.assertEqual(redeem.data['status'], Order.Status.PAID)

        # Admin Analytics reflects users, province, target, and free activation
        analytics = self.admin_client.get('/api/billing/admin/analytics/')
        self.assertEqual(analytics.status_code, 200)
        self.assertEqual(analytics.data['users']['participants_count'], 1)
        self.assertEqual(analytics.data['users']['verified_emails_count'], 1)
        self.assertEqual(analytics.data['users']['top_provinces'][0]['province'], 'DI Yogyakarta')
        self.assertEqual(analytics.data['revenue']['free_activations_count'], 1)
        self.assertGreaterEqual(analytics.data['assessments']['active_exams_count'], 1)

    def test_package_assessment_status_disclaimer_and_legacy_payload_compatibility(self):
        # Legacy POST payload without assessment_status or disclaimer_text
        create_res = self.admin_client.post(
            '/api/billing/admin/packages/',
            data={
                'code': 'PKG-TOEFL-PREP',
                'slug': 'paket-toefl-preparation-2026',
                'title': 'Paket TOEFL Preparation & Prediksi',
                'price_idr': 89000,
                'duration_days': 90,
                'exam_ids': [self.exam.id],
            },
            format='json',
        )
        self.assertEqual(create_res.status_code, 201)
        pkg_id = create_res.data['id']
        self.assertEqual(
            create_res.data['assessment_status'],
            AssessmentStatus.PREPARATION_SIMULATION,
        )
        self.assertEqual(create_res.data['assessment_status_label'], 'Simulasi Persiapan')
        self.assertIn('bukan sertifikasi resmi', create_res.data['effective_disclaimer'].lower())
        self.assertEqual(
            create_res.data['exams'][0]['assessment_status'],
            AssessmentStatus.PREPARATION_SIMULATION,
        )

        # Admin updates assessment_status & custom disclaimer_text
        custom_disclaimer = 'Asesmen buatan organisasi untuk seleksi internal kandidat.'
        patch_res = self.admin_client.patch(
            f'/api/billing/admin/packages/{pkg_id}/',
            data={
                'assessment_status': AssessmentStatus.ORGANIZATION_CUSTOM,
                'disclaimer_text': custom_disclaimer,
            },
            format='json',
        )
        self.assertEqual(patch_res.status_code, 200)
        self.assertEqual(
            patch_res.data['assessment_status'],
            AssessmentStatus.ORGANIZATION_CUSTOM,
        )
        self.assertEqual(patch_res.data['assessment_status_label'], 'Asesmen Buatan Organisasi')
        self.assertEqual(patch_res.data['effective_disclaimer'], custom_disclaimer)

        # Invalid assessment_status rejected with 400
        bad_res = self.admin_client.patch(
            f'/api/billing/admin/packages/{pkg_id}/',
            data={'assessment_status': 'OFFICIAL_GUARANTEE'},
            format='json',
        )
        self.assertEqual(bad_res.status_code, 400)

        # Legacy PATCH (only price_idr) must NOT overwrite assessment_status or disclaimer_text
        legacy_patch = self.admin_client.patch(
            f'/api/billing/admin/packages/{pkg_id}/',
            data={'price_idr': 79000},
            format='json',
        )
        self.assertEqual(legacy_patch.status_code, 200)
        self.assertEqual(legacy_patch.data['price_idr'], 79000)
        self.assertEqual(
            legacy_patch.data['assessment_status'],
            AssessmentStatus.ORGANIZATION_CUSTOM,
        )
        self.assertEqual(legacy_patch.data['disclaimer_text'], custom_disclaimer)

        # Public catalog endpoint exposes compliance attributes
        public_detail = self.participant_client.get(
            '/api/billing/packages/paket-toefl-preparation-2026/'
        )
        self.assertEqual(public_detail.status_code, 200)
        self.assertEqual(
            public_detail.data['assessment_status'],
            AssessmentStatus.ORGANIZATION_CUSTOM,
        )
        self.assertEqual(public_detail.data['effective_disclaimer'], custom_disclaimer)
