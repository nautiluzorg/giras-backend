import json

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from rest_framework.test import APIClient

from accounts.models import AuditLog, ParticipantProfile
from accounts.services import change_user_password
from config.permissions import ROLE_ADMIN, ROLE_PARTICIPANT, assign_role, ensure_default_roles

from .models import (
    ClassGroup,
    ClassGroupMember,
    Organization,
    OrganizationBranch,
    OrganizationMember,
)
from .services import add_or_update_member, create_organization

User = get_user_model()


class OrganizationMultiTenantAPITests(TestCase):
    def setUp(self):
        ensure_default_roles()
        self.client = APIClient()

        self.platform_admin = User.objects.create_user(
            username='plat_admin',
            email='plat_admin@giras.id',
            password='StrongPassword123!',
        )
        assign_role(self.platform_admin, ROLE_ADMIN)

        self.org_a_admin = User.objects.create_user(
            username='admin_sman1',
            email='admin@sman1.sch.id',
            password='StrongPassword123!',
        )
        self.org_a_teacher = User.objects.create_user(
            username='guru_sman1',
            email='guru@sman1.sch.id',
            password='StrongPassword123!',
        )
        self.org_b_admin = User.objects.create_user(
            username='admin_bimbelb',
            email='admin@bimbelb.id',
            password='StrongPassword123!',
        )
        self.student_multi = User.objects.create_user(
            username='siswa_multi',
            email='siswa.multi@example.com',
            password='ExistingPassword123!',
        )
        assign_role(self.student_multi, ROLE_PARTICIPANT)

        self.org_a = create_organization(
            code='SMAN1-BDG',
            name='SMAN 1 Bandung',
            org_type=Organization.OrgType.SCHOOL,
            city='Bandung',
            owner_user=self.org_a_admin,
            actor=self.platform_admin,
        )
        self.org_b = create_organization(
            code='BIMBEL-B',
            name='Bimbel Bintang',
            org_type=Organization.OrgType.BIMBEL,
            city='Jakarta',
            owner_user=self.org_b_admin,
            actor=self.platform_admin,
        )

        self.branch_a = OrganizationBranch.objects.create(
            organization=self.org_a,
            code='UTAMA',
            name='Kampus Utama',
            city='Bandung',
        )
        self.branch_b = OrganizationBranch.objects.create(
            organization=self.org_b,
            code='JAKSEL',
            name='Cabang Jaksel',
            city='Jakarta',
        )

        self.teacher_a_member, _ = add_or_update_member(
            organization=self.org_a,
            user=self.org_a_teacher,
            role=OrganizationMember.Role.TEACHER,
            branch=self.branch_a,
            member_code='NIP-001',
            actor=self.org_a_admin,
        )
        self.student_a_member, _ = add_or_update_member(
            organization=self.org_a,
            user=self.student_multi,
            role=OrganizationMember.Role.STUDENT,
            branch=self.branch_a,
            member_code='NIS-001',
            actor=self.org_a_admin,
        )
        self.student_b_member, _ = add_or_update_member(
            organization=self.org_b,
            user=self.student_multi,
            role=OrganizationMember.Role.STUDENT,
            branch=self.branch_b,
            member_code='BMB-001',
            actor=self.org_b_admin,
        )

    def test_platform_admin_can_create_org_and_non_admin_is_forbidden(self):
        self.client.force_authenticate(user=self.org_a_admin)
        forbidden = self.client.post(
            '/api/organizations/',
            {'code': 'SMAN2', 'name': 'SMAN 2', 'org_type': 'SCHOOL'},
            format='json',
        )
        self.assertEqual(forbidden.status_code, 403)

        self.client.force_authenticate(user=self.platform_admin)
        created = self.client.post(
            '/api/organizations/',
            {
                'code': 'SMAN2-SBY',
                'name': 'SMAN 2 Surabaya',
                'org_type': 'SCHOOL',
                'city': 'Surabaya',
                'owner_user_id': self.org_a_teacher.id,
            },
            format='json',
        )
        self.assertEqual(created.status_code, 201)
        org_id = created.data['id']
        self.assertTrue(
            OrganizationMember.objects.filter(
                organization_id=org_id,
                user=self.org_a_teacher,
                role=OrganizationMember.Role.ORG_ADMIN,
            ).exists()
        )
        self.assertTrue(
            AuditLog.objects.filter(
                action=AuditLog.Action.ORG_CREATED,
                target_type='Organization',
                target_id=str(org_id),
            ).exists()
        )

    def test_single_user_can_belong_to_multiple_organizations_and_list_scoped(self):
        self.client.force_authenticate(user=self.student_multi)
        resp = self.client.get('/api/organizations/')
        self.assertEqual(resp.status_code, 200)
        ids = {item['id'] for item in resp.data['results']}
        self.assertEqual(ids, {self.org_a.id, self.org_b.id})
        for item in resp.data['results']:
            self.assertEqual(item['my_role'], OrganizationMember.Role.STUDENT)

    def test_strict_cross_tenant_isolation_between_org_a_and_org_b(self):
        class_b = ClassGroup.objects.create(
            organization=self.org_b,
            branch=self.branch_b,
            code='BATCH-1',
            name='Batch UTBK 1',
            academic_year='2026/2027',
            group_type=ClassGroup.GroupType.BATCH,
        )

        # Org A admin cannot access Org B endpoints
        self.client.force_authenticate(user=self.org_a_admin)
        self.assertEqual(self.client.get(f'/api/organizations/{self.org_b.id}/').status_code, 403)
        self.assertEqual(
            self.client.get(f'/api/organizations/{self.org_b.id}/members/').status_code,
            403,
        )
        self.assertEqual(
            self.client.patch(
                f'/api/organizations/{self.org_b.id}/branches/{self.branch_b.id}/',
                {'name': 'Hijacked'},
                format='json',
            ).status_code,
            403,
        )

        # Org A admin cannot inject Org B's branch or Org B's member into Org A resources
        bad_class = self.client.post(
            f'/api/organizations/{self.org_a.id}/classes/',
            {
                'code': 'XII-IPA-1',
                'name': 'XII IPA 1',
                'branch': self.branch_b.id,
            },
            format='json',
        )
        self.assertEqual(bad_class.status_code, 400)

        good_class = self.client.post(
            f'/api/organizations/{self.org_a.id}/classes/',
            {
                'code': 'XII-IPA-1',
                'name': 'XII IPA 1',
                'academic_year': '2026/2027',
                'branch': self.branch_a.id,
            },
            format='json',
        )
        self.assertEqual(good_class.status_code, 201)
        class_a_id = good_class.data['id']

        cross_member_add = self.client.post(
            f'/api/organizations/{self.org_a.id}/classes/{class_a_id}/members/',
            {'member_id': self.student_b_member.id},
            format='json',
        )
        self.assertEqual(cross_member_add.status_code, 400)

        # Cross-tenant class lookup via Org A URL must return 404
        self.assertEqual(
            self.client.get(f'/api/organizations/{self.org_a.id}/classes/{class_b.id}/').status_code,
            404,
        )

    def test_role_permissions_for_teacher_and_student_within_org(self):
        # Teacher can create class & add students, cannot manage org members
        self.client.force_authenticate(user=self.org_a_teacher)
        create_cls = self.client.post(
            f'/api/organizations/{self.org_a.id}/classes/',
            {'code': 'XI-IPS-1', 'name': 'XI IPS 1', 'academic_year': '2026/2027'},
            format='json',
        )
        self.assertEqual(create_cls.status_code, 201)
        cls_id = create_cls.data['id']

        enroll = self.client.post(
            f'/api/organizations/{self.org_a.id}/classes/{cls_id}/members/',
            {'member_id': self.student_a_member.id},
            format='json',
        )
        self.assertEqual(enroll.status_code, 201)

        forbidden_add_member = self.client.post(
            f'/api/organizations/{self.org_a.id}/members/',
            {'username': 'siswa_multi', 'role': 'TEACHER'},
            format='json',
        )
        self.assertEqual(forbidden_add_member.status_code, 403)

        # Student can view org & class list, cannot list all members or create class
        self.client.force_authenticate(user=self.student_multi)
        self.assertEqual(self.client.get(f'/api/organizations/{self.org_a.id}/').status_code, 200)
        self.assertEqual(
            self.client.get(f'/api/organizations/{self.org_a.id}/classes/').status_code,
            200,
        )
        self.assertEqual(
            self.client.get(f'/api/organizations/{self.org_a.id}/members/').status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                f'/api/organizations/{self.org_a.id}/classes/',
                {'code': 'HACK', 'name': 'Hack'},
                format='json',
            ).status_code,
            403,
        )

    def test_bulk_csv_import_links_existing_and_auto_creates_new_students_safely(self):
        class_a = ClassGroup.objects.create(
            organization=self.org_a,
            branch=self.branch_a,
            code='XII-IPA-2',
            name='XII IPA 2',
            academic_year='2026/2027',
        )
        csv_body = (
            'username,email,full_name,member_code,role,branch_code,class_code\n'
            'siswa_multi,siswa.multi@example.com,Siswa Multi,NIS-EXISTING,STUDENT,UTAMA,XII-IPA-2\n'
            'budi.santoso,budi.santoso@sman1.sch.id,Budi Santoso,NIS-NEW-01,STUDENT,UTAMA,XII-IPA-2\n'
            ',,,NIS-INVALID,STUDENT,UTAMA,XII-IPA-2\n'
        ).encode('utf-8')

        self.client.force_authenticate(user=self.org_a_admin)

        # Download template works
        tmpl = self.client.get(f'/api/organizations/{self.org_a.id}/members/import-template/')
        self.assertEqual(tmpl.status_code, 200)
        self.assertIn('username,email,full_name', tmpl.content.decode('utf-8'))

        # Dry run validates without creating user
        dry_file = SimpleUploadedFile('members.csv', csv_body, content_type='text/csv')
        dry_resp = self.client.post(
            f'/api/organizations/{self.org_a.id}/members/import/',
            {'file': dry_file, 'dry_run': 'true'},
            format='multipart',
        )
        self.assertEqual(dry_resp.status_code, 200)
        self.assertTrue(dry_resp.data['dry_run'])
        self.assertEqual(dry_resp.data['valid_rows'], 2)
        self.assertEqual(dry_resp.data['failed_count'], 1)
        self.assertFalse(User.objects.filter(username='budi.santoso').exists())

        # Actual import
        real_file = SimpleUploadedFile('members.csv', csv_body, content_type='text/csv')
        resp = self.client.post(
            f'/api/organizations/{self.org_a.id}/members/import/',
            {'file': real_file},
            format='multipart',
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data['created_users_count'], 1)
        self.assertEqual(resp.data['linked_existing_count'], 1)
        self.assertEqual(resp.data['enrolled_class_count'], 2)
        self.assertEqual(resp.data['failed_count'], 1)
        self.assertEqual(len(resp.data['created_accounts']), 1)

        temp_password = resp.data['created_accounts'][0]['temporary_password']
        self.assertTrue(len(temp_password) >= 8)

        # Existing user password MUST remain untouched
        self.student_multi.refresh_from_db()
        self.assertTrue(self.student_multi.check_password('ExistingPassword123!'))

        # Newly created user has Participant role, must_change_password=True, enrolled in class
        budi = User.objects.get(username='budi.santoso')
        self.assertTrue(budi.check_password(temp_password))
        self.assertTrue(budi.groups.filter(name=ROLE_PARTICIPANT).exists())
        profile = ParticipantProfile.objects.get(user=budi)
        self.assertTrue(profile.must_change_password)
        self.assertTrue(
            ClassGroupMember.objects.filter(
                class_group=class_a,
                member__user=budi,
                is_active=True,
            ).exists()
        )

        # Changing password clears must_change_password
        change_user_password(
            user=budi,
            old_password=temp_password,
            new_password='NewStrongPassword999!',
        )
        profile.refresh_from_db()
        self.assertFalse(profile.must_change_password)

        # Audit log recorded & MUST NOT contain temporary_password plaintext
        audit = AuditLog.objects.filter(
            action=AuditLog.Action.ORG_MEMBERS_IMPORTED,
            target_id=str(self.org_a.id),
        ).first()
        self.assertIsNotNone(audit)
        serialized_audit = json.dumps({'after': audit.after_data, 'summary': audit.summary})
        self.assertNotIn(temp_password, serialized_audit)
