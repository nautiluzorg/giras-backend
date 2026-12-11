"""Tests for B2B Institutional Subscription Plans, Quota Enforcement & Entitlements (Task 2.7)."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import AuditLog
from config.permissions import ROLE_ADMIN, assign_role, ensure_default_roles
from organizations.models import Organization, OrganizationMember
from organizations.services import add_or_update_member, create_organization
from questions.services.authoring import create_manual_question
from questions.services.review import (
    publish_question_version,
    review_question_version,
    submit_version_for_review,
)

from .models import OrganizationSubscription, SubscriptionPlan

User = get_user_model()


class B2BSubscriptionAndQuotaTests(TestCase):
    def setUp(self):
        ensure_default_roles()
        self.client = APIClient()

        self.plat_admin = User.objects.create_user(
            username='sub_plat_admin',
            email='sub_plat@giras.id',
            password='StrongPassword123!',
        )
        assign_role(self.plat_admin, ROLE_ADMIN)

        self.org_a_admin = User.objects.create_user(
            username='sub_admin_a',
            email='admin_a@sekolah.id',
            password='StrongPassword123!',
        )
        self.org_b_admin = User.objects.create_user(
            username='sub_admin_b',
            email='admin_b@bimbel.id',
            password='StrongPassword123!',
        )
        self.teacher_candidate = User.objects.create_user(
            username='sub_teacher_cand',
            email='teacher@sekolah.id',
            password='StrongPassword123!',
        )
        self.student_1 = User.objects.create_user(
            username='sub_student_1',
            email='s1@sekolah.id',
            password='StrongPassword123!',
        )
        self.student_2 = User.objects.create_user(
            username='sub_student_2',
            email='s2@sekolah.id',
            password='StrongPassword123!',
        )
        self.student_3 = User.objects.create_user(
            username='sub_student_3',
            email='s3@sekolah.id',
            password='StrongPassword123!',
        )

        self.org_a = create_organization(
            code='ORG-SUB-A',
            name='SMAN Subscription A',
            org_type=Organization.OrgType.SCHOOL,
            owner_user=self.org_a_admin,
            actor=self.plat_admin,
        )
        self.org_b = create_organization(
            code='ORG-SUB-B',
            name='Bimbel Subscription B',
            org_type=Organization.OrgType.BIMBEL,
            settings={'can_use_platform_bank': True},
            owner_user=self.org_b_admin,
            actor=self.plat_admin,
        )

        # Create 1 PUBLISHED global platform question
        qv = create_manual_question(
            {
                'code': 'SUB-GLOBAL-Q1',
                'question_text': 'Berapakah hasil 5 x 5?',
                'question_type': 'SINGLE_CHOICE',
                'difficulty': 'EASY',
                'options': [
                    {'option_text': '20', 'is_correct': False},
                    {'option_text': '25', 'is_correct': True},
                ],
            },
            author=self.plat_admin,
        )
        submit_version_for_review(qv, actor=self.plat_admin)
        review_question_version(qv, reviewer=self.plat_admin, decision='APPROVED')
        self.global_published = publish_question_version(qv, actor=self.plat_admin)

    def test_subscription_plan_crud_audit_and_public_listing(self):
        # Non-admin cannot create plan
        self.client.force_authenticate(user=self.org_a_admin)
        resp = self.client.post(
            '/api/billing/admin/subscription-plans/',
            {'code': 'UNAUTH-PLAN', 'name': 'Tidak Boleh'},
            format='json',
        )
        self.assertEqual(resp.status_code, 403)

        # Platform Admin creates active & inactive plans
        self.client.force_authenticate(user=self.plat_admin)
        resp_active = self.client.post(
            '/api/billing/admin/subscription-plans/',
            {
                'code': 'school-starter',
                'name': 'Paket Sekolah Starter',
                'billing_cycle': 'ANNUAL',
                'price_idr': 2500000,
                'max_active_participants': 150,
                'max_staff_admins': 10,
                'max_exams': 20,
                'storage_quota_mb': 1024,
                'can_use_platform_bank': True,
                'is_active': True,
                'display_order': 1,
            },
            format='json',
        )
        self.assertEqual(resp_active.status_code, 201, resp_active.data)
        self.assertEqual(resp_active.data['code'], 'SCHOOL-STARTER')
        plan_id = resp_active.data['id']

        resp_hidden = self.client.post(
            '/api/billing/admin/subscription-plans/',
            {
                'code': 'LEGACY-HIDDEN',
                'name': 'Paket Lama Nonaktif',
                'price_idr': 1000000,
                'is_active': False,
                'display_order': 99,
            },
            format='json',
        )
        self.assertEqual(resp_hidden.status_code, 201)

        # Audit log recorded for creation
        self.assertTrue(
            AuditLog.objects.filter(
                action=AuditLog.Action.SUBSCRIPTION_PLAN_CREATED,
                target_type='SubscriptionPlan',
                target_id=str(plan_id),
            ).exists()
        )

        # PATCH plan updates & logs audit
        resp_patch = self.client.patch(
            f'/api/billing/admin/subscription-plans/{plan_id}/',
            {'price_idr': 3000000},
            format='json',
        )
        self.assertEqual(resp_patch.status_code, 200)
        self.assertEqual(resp_patch.data['price_idr'], 3000000)
        self.assertTrue(
            AuditLog.objects.filter(
                action=AuditLog.Action.SUBSCRIPTION_PLAN_UPDATED,
                target_type='SubscriptionPlan',
                target_id=str(plan_id),
            ).exists()
        )

        # Public listing shows only active plans
        self.client.force_authenticate(user=None)
        pub_resp = self.client.get('/api/billing/subscription-plans/')
        self.assertEqual(pub_resp.status_code, 200)
        codes = [item['code'] for item in pub_resp.data]
        self.assertIn('SCHOOL-STARTER', codes)
        self.assertNotIn('LEGACY-HIDDEN', codes)

    def test_org_subscription_quota_enforcement_override_and_platform_bank(self):
        self.client.force_authenticate(user=self.plat_admin)
        plan_resp = self.client.post(
            '/api/billing/admin/subscription-plans/',
            {
                'code': 'MICRO-SCHOOL',
                'name': 'Micro School',
                'billing_cycle': 'SEMESTER',
                'price_idr': 500000,
                'max_active_participants': 2,
                'max_staff_admins': 1,
                'max_exams': 1,
                'storage_quota_mb': 250,
                'can_use_platform_bank': False,
            },
            format='json',
        )
        self.assertEqual(plan_resp.status_code, 201)
        plan_id = plan_resp.data['id']

        now = timezone.now()
        sub_resp = self.client.post(
            '/api/billing/admin/org-subscriptions/',
            {
                'organization': self.org_a.id,
                'plan': plan_id,
                'status': OrganizationSubscription.Status.ACTIVE,
                'starts_at': (now - timedelta(days=1)).isoformat(),
                'ends_at': (now + timedelta(days=180)).isoformat(),
                'notes': 'Langganan semester ganjil',
            },
            format='json',
        )
        self.assertEqual(sub_resp.status_code, 201, sub_resp.data)
        sub_id = sub_resp.data['id']
        self.assertTrue(
            AuditLog.objects.filter(
                action=AuditLog.Action.ORG_SUBSCRIPTION_CREATED,
                target_type='OrganizationSubscription',
                target_id=str(sub_id),
            ).exists()
        )

        # Org A Admin checks subscription & quota status
        self.client.force_authenticate(user=self.org_a_admin)
        status_resp = self.client.get(f'/api/organizations/{self.org_a.id}/subscription/')
        self.assertEqual(status_resp.status_code, 200, status_resp.data)
        self.assertIsNotNone(status_resp.data['active_subscription'])
        quota = status_resp.data['quota_status']
        self.assertTrue(quota['has_active_subscription'])
        self.assertEqual(quota['active_participants_used'], 0)
        self.assertEqual(quota['max_active_participants'], 2)
        self.assertEqual(quota['active_staff_used'], 1)
        self.assertEqual(quota['max_staff_admins'], 1)
        self.assertEqual(quota['exams_used'], 0)
        self.assertEqual(quota['max_exams'], 1)
        self.assertFalse(quota['can_use_platform_bank'])
        self.assertTrue(quota['warning_threshold_reached'])

        # 1) Staff quota is already 1/1 -> adding a TEACHER fails with 400
        staff_fail = self.client.post(
            f'/api/organizations/{self.org_a.id}/members/',
            {'username': self.teacher_candidate.username, 'role': 'TEACHER'},
            format='json',
        )
        self.assertEqual(staff_fail.status_code, 400)

        # 2) Student quota allows 2 students
        s1_resp = self.client.post(
            f'/api/organizations/{self.org_a.id}/members/',
            {'username': self.student_1.username, 'role': 'STUDENT'},
            format='json',
        )
        self.assertEqual(s1_resp.status_code, 201)
        s2_resp = self.client.post(
            f'/api/organizations/{self.org_a.id}/members/',
            {'username': self.student_2.username, 'role': 'STUDENT'},
            format='json',
        )
        self.assertEqual(s2_resp.status_code, 201)

        # 3rd student fails with 400
        s3_fail = self.client.post(
            f'/api/organizations/{self.org_a.id}/members/',
            {'username': self.student_3.username, 'role': 'STUDENT'},
            format='json',
        )
        self.assertEqual(s3_fail.status_code, 400)

        # CSV import exceeding seat quota must NOT leave orphan User accounts behind
        csv_content = (
            'username,email,full_name,member_code,role\n'
            'csv_orphan_student,orphan@sekolah.id,Orphan Student,NIS999,STUDENT\n'
        ).encode('utf-8')
        csv_file = SimpleUploadedFile('students.csv', csv_content, content_type='text/csv')
        csv_resp = self.client.post(
            f'/api/organizations/{self.org_a.id}/members/import/',
            {'file': csv_file},
            format='multipart',
        )
        self.assertEqual(csv_resp.status_code, 200, csv_resp.data)
        self.assertEqual(csv_resp.data['created_users_count'], 0)
        self.assertEqual(len(csv_resp.data['errors']), 1)
        self.assertFalse(User.objects.filter(username='csv_orphan_student').exists())

        # 3) Exam quota allows 1 active exam, rejects 2nd
        ex1_resp = self.client.post(
            f'/api/organizations/{self.org_a.id}/exams/',
            {
                'code': 'EX-SUB-1',
                'title': 'Ujian Internal Pertama',
                'duration': 60,
            },
            format='json',
        )
        self.assertEqual(ex1_resp.status_code, 201, ex1_resp.data)

        ex2_fail = self.client.post(
            f'/api/organizations/{self.org_a.id}/exams/',
            {
                'code': 'EX-SUB-2',
                'title': 'Ujian Internal Kedua',
                'duration': 60,
            },
            format='json',
        )
        self.assertEqual(ex2_fail.status_code, 400)
        self.assertIn('detail', ex2_fail.data)

        # 4) Global platform bank blocked because plan.can_use_platform_bank=False
        q_blocked = self.client.get(
            f'/api/organizations/{self.org_a.id}/questions/?include_platform=true'
        )
        self.assertEqual(q_blocked.status_code, 200)
        q_ids_blocked = {item['id'] for item in q_blocked.data['results']}
        self.assertNotIn(self.global_published.id, q_ids_blocked)

        # 5) Platform Admin applies seat/exam override & enables platform bank on plan
        self.client.force_authenticate(user=self.plat_admin)
        override_resp = self.client.patch(
            f'/api/billing/admin/org-subscriptions/{sub_id}/',
            {
                'seat_limit_override': 5,
                'exam_limit_override': 3,
            },
            format='json',
        )
        self.assertEqual(override_resp.status_code, 200)
        self.assertEqual(override_resp.data['effective_max_participants'], 5)
        self.assertEqual(override_resp.data['effective_max_exams'], 3)
        self.assertTrue(
            AuditLog.objects.filter(
                action=AuditLog.Action.ORG_SUBSCRIPTION_UPDATED,
                target_type='OrganizationSubscription',
                target_id=str(sub_id),
            ).exists()
        )

        plan_enable_resp = self.client.patch(
            f'/api/billing/admin/subscription-plans/{plan_id}/',
            {'can_use_platform_bank': True},
            format='json',
        )
        self.assertEqual(plan_enable_resp.status_code, 200)

        # Now 3rd student, 2nd exam, and global bank read all succeed!
        self.client.force_authenticate(user=self.org_a_admin)
        s3_ok = self.client.post(
            f'/api/organizations/{self.org_a.id}/members/',
            {'username': self.student_3.username, 'role': 'STUDENT'},
            format='json',
        )
        self.assertEqual(s3_ok.status_code, 201)

        ex2_ok = self.client.post(
            f'/api/organizations/{self.org_a.id}/exams/',
            {
                'code': 'EX-SUB-2',
                'title': 'Ujian Internal Kedua',
                'duration': 60,
            },
            format='json',
        )
        self.assertEqual(ex2_ok.status_code, 201, ex2_ok.data)

        q_allowed = self.client.get(
            f'/api/organizations/{self.org_a.id}/questions/?include_platform=true'
        )
        self.assertEqual(q_allowed.status_code, 200)
        q_ids_allowed = {item['id'] for item in q_allowed.data['results']}
        self.assertIn(self.global_published.id, q_ids_allowed)

    def test_expired_subscription_blocks_actions_and_tenant_rbac_isolation(self):
        plan = SubscriptionPlan.objects.create(
            code='EXPIRED-TEST-PLAN',
            name='Expired Plan',
            max_active_participants=50,
            max_staff_admins=10,
            max_exams=10,
            can_use_platform_bank=True,
        )
        now = timezone.now()
        OrganizationSubscription.objects.create(
            organization=self.org_b,
            plan=plan,
            status=OrganizationSubscription.Status.EXPIRED,
            starts_at=now - timedelta(days=90),
            ends_at=now - timedelta(days=1),
            created_by=self.plat_admin,
        )

        # Org B Admin sees expired status and cannot add members/exams or read global bank
        self.client.force_authenticate(user=self.org_b_admin)
        sub_status = self.client.get(f'/api/organizations/{self.org_b.id}/subscription/')
        self.assertEqual(sub_status.status_code, 200)
        self.assertIsNone(sub_status.data['active_subscription'])
        self.assertFalse(sub_status.data['quota_status']['has_active_subscription'])
        self.assertTrue(sub_status.data['quota_status']['has_expired_subscription'])
        self.assertFalse(sub_status.data['quota_status']['can_use_platform_bank'])

        add_member_fail = self.client.post(
            f'/api/organizations/{self.org_b.id}/members/',
            {'username': self.student_1.username, 'role': 'STUDENT'},
            format='json',
        )
        self.assertEqual(add_member_fail.status_code, 400)

        create_exam_fail = self.client.post(
            f'/api/organizations/{self.org_b.id}/exams/',
            {'code': 'EX-EXP-1', 'title': 'Ujian Expired', 'duration': 30},
            format='json',
        )
        self.assertEqual(create_exam_fail.status_code, 400)
        self.assertIn('detail', create_exam_fail.data)

        # Cross-tenant isolation: Org B admin cannot view Org A subscription
        cross_resp = self.client.get(f'/api/organizations/{self.org_a.id}/subscription/')
        self.assertEqual(cross_resp.status_code, 403)

        # Student in Org A cannot view Org A subscription
        add_or_update_member(
            organization=self.org_a,
            user=self.student_1,
            role=OrganizationMember.Role.STUDENT,
            actor=self.org_a_admin,
        )
        self.client.force_authenticate(user=self.student_1)
        student_resp = self.client.get(f'/api/organizations/{self.org_a.id}/subscription/')
        self.assertEqual(student_resp.status_code, 403)

        # Org A admin cannot access Platform Admin subscription management endpoint
        self.client.force_authenticate(user=self.org_a_admin)
        admin_list_resp = self.client.get('/api/billing/admin/org-subscriptions/')
        self.assertEqual(admin_list_resp.status_code, 403)
