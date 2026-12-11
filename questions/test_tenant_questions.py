from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from rest_framework.test import APIClient

from config.permissions import ROLE_ADMIN, assign_role, ensure_default_roles
from organizations.models import Organization, OrganizationMember
from organizations.services import add_or_update_member, create_organization

from .models import (
    ContentVisibility,
    Question,
    QuestionBankItem,
    QuestionVersion,
)
from .services.authoring import create_manual_question
from .services.review import (
    publish_question_version,
    review_question_version,
    submit_version_for_review,
)

User = get_user_model()


class TenantQuestionBankIsolationTests(TestCase):
    def setUp(self):
        ensure_default_roles()
        self.client = APIClient()

        self.plat_admin = User.objects.create_user(
            username='q_plat_admin',
            email='q_plat@giras.id',
            password='StrongPassword123!',
        )
        assign_role(self.plat_admin, ROLE_ADMIN)

        self.org_a_admin = User.objects.create_user(
            username='q_admin_a',
            email='admin_a@sekolah.id',
            password='StrongPassword123!',
        )
        self.org_a_teacher = User.objects.create_user(
            username='q_teacher_a',
            email='teacher_a@sekolah.id',
            password='StrongPassword123!',
        )
        self.org_a_student = User.objects.create_user(
            username='q_student_a',
            email='student_a@sekolah.id',
            password='StrongPassword123!',
        )
        self.org_b_admin = User.objects.create_user(
            username='q_admin_b',
            email='admin_b@bimbel.id',
            password='StrongPassword123!',
        )

        self.org_a = create_organization(
            code='ORG-Q-A',
            name='SMA Harapan A',
            org_type=Organization.OrgType.SCHOOL,
            owner_user=self.org_a_admin,
            actor=self.plat_admin,
        )
        self.org_b = create_organization(
            code='ORG-Q-B',
            name='Bimbel Cerdas B',
            org_type=Organization.OrgType.BIMBEL,
            settings={'can_use_platform_bank': False},
            owner_user=self.org_b_admin,
            actor=self.plat_admin,
        )
        add_or_update_member(
            organization=self.org_a,
            user=self.org_a_teacher,
            role=OrganizationMember.Role.TEACHER,
            actor=self.org_a_admin,
        )
        add_or_update_member(
            organization=self.org_a,
            user=self.org_a_student,
            role=OrganizationMember.Role.STUDENT,
            actor=self.org_a_admin,
        )

        # Create 1 PUBLISHED global platform question + 1 DRAFT global question
        self.global_published = create_manual_question(
            {
                'code': 'GLOBAL-PUB-1',
                'question_text': 'Berapakah hasil 2 + 2?',
                'question_type': 'SINGLE_CHOICE',
                'difficulty': 'EASY',
                'options': [
                    {'option_text': '3', 'is_correct': False},
                    {'option_text': '4', 'is_correct': True},
                ],
            },
            author=self.plat_admin,
        )
        submit_version_for_review(self.global_published, actor=self.plat_admin)
        review_question_version(
            self.global_published,
            reviewer=self.plat_admin,
            decision='APPROVED',
        )
        self.global_published = publish_question_version(
            self.global_published,
            actor=self.plat_admin,
        )

        self.global_draft = create_manual_question(
            {
                'code': 'GLOBAL-DRAFT-1',
                'question_text': 'Draft rahasia platform',
                'question_type': 'SINGLE_CHOICE',
                'difficulty': 'MEDIUM',
                'options': [
                    {'option_text': 'A', 'is_correct': True},
                    {'option_text': 'B', 'is_correct': False},
                ],
            },
            author=self.plat_admin,
        )

    def test_org_teacher_and_admin_full_question_lifecycle_and_strict_cross_tenant_isolation(self):
        # 1. Org A Teacher creates private bank, stimulus, and manual question
        self.client.force_authenticate(user=self.org_a_teacher)
        bank_resp = self.client.post(
            f'/api/organizations/{self.org_a.id}/question-banks/',
            {'code': 'BANK-A-MAT', 'name': 'Bank Matematika SMA A'},
            format='json',
        )
        self.assertEqual(bank_resp.status_code, 201)
        self.assertEqual(bank_resp.data['organization'], self.org_a.id)
        self.assertEqual(bank_resp.data['visibility'], ContentVisibility.ORG_PRIVATE)
        bank_a_id = bank_resp.data['id']

        stim_resp = self.client.post(
            f'/api/organizations/{self.org_a.id}/stimuli/',
            {'title': 'Wacana Internal A', 'content': 'Isi bacaan internal.'},
            format='json',
        )
        self.assertEqual(stim_resp.status_code, 201)
        stim_a_id = stim_resp.data['id']

        q_resp = self.client.post(
            f'/api/organizations/{self.org_a.id}/questions/',
            {
                'code': 'ORGA-Q001',
                'question_text': 'Berapakah turunan dari x^2?',
                'question_type': 'SINGLE_CHOICE',
                'difficulty': 'MEDIUM',
                'question_bank_id': bank_a_id,
                'stimulus_id': stim_a_id,
                'options': [
                    {'option_text': '2x', 'is_correct': True},
                    {'option_text': 'x', 'is_correct': False},
                ],
            },
            format='json',
        )
        self.assertEqual(q_resp.status_code, 201)
        self.assertEqual(q_resp.data['organization'], self.org_a.id)
        self.assertEqual(q_resp.data['visibility'], ContentVisibility.ORG_PRIVATE)
        ver_a_id = q_resp.data['id']
        q_a_id = q_resp.data['question']

        # Edit draft + submit review
        patch_resp = self.client.patch(
            f'/api/organizations/{self.org_a.id}/questions/versions/{ver_a_id}/',
            {'explanation': 'Aturan pangkat turunan.'},
            format='json',
        )
        self.assertEqual(patch_resp.status_code, 200)
        self.assertEqual(patch_resp.data['explanation'], 'Aturan pangkat turunan.')

        sub_resp = self.client.post(
            f'/api/organizations/{self.org_a.id}/questions/versions/{ver_a_id}/submit-review/',
            {'comment': 'Mohon tinjau'},
            format='json',
        )
        self.assertEqual(sub_resp.status_code, 200)
        self.assertEqual(sub_resp.data['workflow_status'], QuestionVersion.WorkflowStatus.PENDING_REVIEW)

        # Org A Admin reviews, publishes, then teacher branches v2, admin retires v1
        self.client.force_authenticate(user=self.org_a_admin)
        rev_resp = self.client.post(
            f'/api/organizations/{self.org_a.id}/questions/versions/{ver_a_id}/reviews/',
            {'decision': 'APPROVED', 'comments': 'Oke'},
            format='json',
        )
        self.assertEqual(rev_resp.status_code, 201)

        pub_resp = self.client.post(
            f'/api/organizations/{self.org_a.id}/questions/versions/{ver_a_id}/publish/',
            {},
            format='json',
        )
        self.assertEqual(pub_resp.status_code, 200)
        self.assertEqual(pub_resp.data['workflow_status'], QuestionVersion.WorkflowStatus.PUBLISHED)

        branch_resp = self.client.post(
            f'/api/organizations/{self.org_a.id}/questions/{q_a_id}/versions/',
            {'revision_reason': 'Perbaiki redaksi'},
            format='json',
        )
        self.assertEqual(branch_resp.status_code, 201)
        self.assertEqual(branch_resp.data['version_number'], 2)

        # 2. Strict isolation: Org B admin CANNOT read/mutate Org A bank, stimulus, or question
        self.client.force_authenticate(user=self.org_b_admin)
        self.assertEqual(
            self.client.get(f'/api/organizations/{self.org_b.id}/questions/').data['count'],
            0,
        )
        self.assertEqual(
            self.client.get(
                f'/api/organizations/{self.org_b.id}/questions/versions/{ver_a_id}/'
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.patch(
                f'/api/organizations/{self.org_b.id}/question-banks/{bank_a_id}/',
                {'name': 'Hijacked'},
                format='json',
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                f'/api/organizations/{self.org_b.id}/questions/versions/{ver_a_id}/retire/',
                {},
                format='json',
            ).status_code,
            404,
        )
        # Org B cannot reference Org A's bank or stimulus when creating a question in Org B
        cross_bank = self.client.post(
            f'/api/organizations/{self.org_b.id}/questions/',
            {
                'question_text': 'Cross bank test',
                'question_type': 'SINGLE_CHOICE',
                'question_bank_id': bank_a_id,
                'options': [
                    {'option_text': 'A', 'is_correct': True},
                    {'option_text': 'B', 'is_correct': False},
                ],
            },
            format='json',
        )
        self.assertEqual(cross_bank.status_code, 400)

        cross_stim = self.client.post(
            f'/api/organizations/{self.org_b.id}/questions/',
            {
                'question_text': 'Cross stim test',
                'question_type': 'SINGLE_CHOICE',
                'stimulus_id': stim_a_id,
                'options': [
                    {'option_text': 'A', 'is_correct': True},
                    {'option_text': 'B', 'is_correct': False},
                ],
            },
            format='json',
        )
        self.assertEqual(cross_stim.status_code, 400)

        # Student in Org A is forbidden from org question bank endpoints
        self.client.force_authenticate(user=self.org_a_student)
        self.assertEqual(
            self.client.get(f'/api/organizations/{self.org_a.id}/questions/').status_code,
            403,
        )
        self.assertEqual(
            self.client.get(f'/api/organizations/{self.org_a.id}/question-banks/').status_code,
            403,
        )

    def test_platform_public_bank_read_only_access_controlled_by_can_use_platform_bank(self):
        # Org A has can_use_platform_bank=True (default): sees PUBLISHED global question when include_platform=true, NOT global DRAFT
        self.client.force_authenticate(user=self.org_a_admin)
        without_plat = self.client.get(f'/api/organizations/{self.org_a.id}/questions/')
        self.assertEqual(without_plat.status_code, 200)
        self.assertEqual(without_plat.data['count'], 0)

        with_plat = self.client.get(
            f'/api/organizations/{self.org_a.id}/questions/?include_platform=true'
        )
        self.assertEqual(with_plat.status_code, 200)
        returned_ids = {item['id'] for item in with_plat.data['results']}
        self.assertIn(self.global_published.id, returned_ids)
        self.assertNotIn(self.global_draft.id, returned_ids)

        # Org A CANNOT mutate (patch/retire/branch) global platform question
        self.assertEqual(
            self.client.patch(
                f'/api/organizations/{self.org_a.id}/questions/versions/{self.global_published.id}/',
                {'explanation': 'Tampered'},
                format='json',
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                f'/api/organizations/{self.org_a.id}/questions/versions/{self.global_published.id}/retire/',
                {},
                format='json',
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                f'/api/organizations/{self.org_a.id}/questions/{self.global_published.question_id}/versions/',
                {'revision_reason': 'Illegal branch'},
                format='json',
            ).status_code,
            404,
        )

        # Org B has can_use_platform_bank=False: sees 0 global questions even with include_platform=true
        self.client.force_authenticate(user=self.org_b_admin)
        org_b_plat = self.client.get(
            f'/api/organizations/{self.org_b.id}/questions/?include_platform=true'
        )
        self.assertEqual(org_b_plat.status_code, 200)
        self.assertEqual(org_b_plat.data['count'], 0)

    def test_org_bulk_csv_import_isolates_questions_to_organization_and_bank(self):
        self.client.force_authenticate(user=self.org_a_admin)
        bank_resp = self.client.post(
            f'/api/organizations/{self.org_a.id}/question-banks/',
            {'code': 'BANK-A-IMP', 'name': 'Bank Import A'},
            format='json',
        )
        bank_id = bank_resp.data['id']

        csv_bytes = (
            'question_text,question_type,difficulty,option_a,option_b,correct_options,explanation\n'
            'Ibu kota Jawa Barat adalah?,SINGLE_CHOICE,EASY,Bandung,Surabaya,A,Bandung ibu kota Jabar.\n'
        ).encode('utf-8')

        # Teacher cannot auto_publish
        self.client.force_authenticate(user=self.org_a_teacher)
        teacher_auto = self.client.post(
            f'/api/organizations/{self.org_a.id}/questions/import/',
            {
                'file': SimpleUploadedFile('q.csv', csv_bytes, content_type='text/csv'),
                'question_bank_id': str(bank_id),
                'auto_publish': 'true',
            },
            format='multipart',
        )
        self.assertEqual(teacher_auto.status_code, 403)

        # Org Admin can auto_publish into org bank
        self.client.force_authenticate(user=self.org_a_admin)
        admin_imp = self.client.post(
            f'/api/organizations/{self.org_a.id}/questions/import/',
            {
                'file': SimpleUploadedFile('q.csv', csv_bytes, content_type='text/csv'),
                'question_bank_id': str(bank_id),
                'auto_publish': 'true',
            },
            format='multipart',
        )
        self.assertEqual(admin_imp.status_code, 200)
        self.assertEqual(admin_imp.data['created_count'], 1)
        self.assertEqual(admin_imp.data['workflow_status'], QuestionVersion.WorkflowStatus.PUBLISHED)

        created_q = Question.objects.get(versions__id=admin_imp.data['created_version_ids'][0])
        self.assertEqual(created_q.organization_id, self.org_a.id)
        self.assertEqual(created_q.visibility, ContentVisibility.ORG_PRIVATE)
        self.assertTrue(
            QuestionBankItem.objects.filter(bank_id=bank_id, question=created_q).exists()
        )
