from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from rest_framework.test import APIClient

from accounts.models import AuditLog
from exams.models import Exam, ExamVisibility
from organizations.models import Organization, OrganizationBranch, OrganizationMember
from questions.models import Competency

from .models import CandidateApplication, JobRequisition, RecruitmentStage

User = get_user_model()


class CorporateRecruitmentFoundationTests(TestCase):
    def setUp(self):
        self.org_a = Organization.objects.create(
            code='PT-MAJU',
            name='PT Maju Manufaktur',
            org_type=Organization.OrgType.CORPORATE,
        )
        self.org_b = Organization.objects.create(
            code='PT-LAIN',
            name='PT Kompetitor',
            org_type=Organization.OrgType.CORPORATE,
        )
        self.branch_a = OrganizationBranch.objects.create(
            organization=self.org_a,
            code='PLANT-1',
            name='Pabrik Cikarang',
        )
        self.branch_b = OrganizationBranch.objects.create(
            organization=self.org_b,
            code='PLANT-B',
            name='Pabrik Lain',
        )

        self.hr_user = User.objects.create_user(
            username='hr_maju',
            email='hr@maju.co.id',
            password='StrongPassword123!',
        )
        OrganizationMember.objects.create(
            organization=self.org_a,
            user=self.hr_user,
            role=OrganizationMember.Role.HR_RECRUITER,
        )

        self.teacher_user = User.objects.create_user(
            username='teacher_maju',
            email='teacher@maju.co.id',
            password='StrongPassword123!',
        )
        OrganizationMember.objects.create(
            organization=self.org_a,
            user=self.teacher_user,
            role=OrganizationMember.Role.TEACHER,
        )

        self.other_hr = User.objects.create_user(
            username='hr_lain',
            email='hr@lain.co.id',
            password='StrongPassword123!',
        )
        OrganizationMember.objects.create(
            organization=self.org_b,
            user=self.other_hr,
            role=OrganizationMember.Role.HR_RECRUITER,
        )

        self.existing_candidate_user = User.objects.create_user(
            username='andi_kandidat',
            email='andi@example.com',
            password='StrongPassword123!',
        )

        self.comp_k3 = Competency.objects.create(code='K3-BASIC', name='Keselamatan Kerja (K3)')
        self.exam_a = Exam.objects.create(
            title='Tes K3 & SOP Operator',
            duration=45,
            organization=self.org_a,
            visibility=ExamVisibility.ORG_ONLY,
        )
        self.exam_b = Exam.objects.create(
            title='Tes Rahasia Org B',
            duration=45,
            organization=self.org_b,
            visibility=ExamVisibility.ORG_ONLY,
        )

        self.hr_client = APIClient()
        self.hr_client.force_authenticate(user=self.hr_user)

    def test_hr_can_manage_requisitions_stages_and_candidates_with_audit_logs(self):
        # Create requisition
        res = self.hr_client.post(
            f'/api/organizations/{self.org_a.id}/requisitions/',
            data={
                'code': 'OP-PROD-2026',
                'title': 'Operator Produksi',
                'department': 'Produksi',
                'branch': self.branch_a.id,
                'employment_type': JobRequisition.EmploymentType.CONTRACT,
                'status': JobRequisition.Status.OPEN,
                'target_headcount': 10,
                'target_competencies': [self.comp_k3.id],
            },
            format='json',
        )
        self.assertEqual(res.status_code, 201)
        req_id = res.data['id']
        self.assertEqual(res.data['code'], 'OP-PROD-2026')
        self.assertEqual(res.data['branch_code'], 'PLANT-1')
        self.assertTrue(
            AuditLog.objects.filter(
                action=AuditLog.Action.REQUISITION_CREATED,
                target_id=str(req_id),
            ).exists()
        )

        # Cross-tenant branch is rejected
        bad_branch = self.hr_client.post(
            f'/api/organizations/{self.org_a.id}/requisitions/',
            data={
                'code': 'BAD-BRANCH',
                'title': 'Invalid Branch Req',
                'branch': self.branch_b.id,
            },
            format='json',
        )
        self.assertEqual(bad_branch.status_code, 400)

        # Create stage 1 (CBT) and stage 2 (Interview)
        s1 = self.hr_client.post(
            f'/api/organizations/{self.org_a.id}/requisitions/{req_id}/stages/',
            data={
                'stage_order': 1,
                'name': 'Tes CBT K3 & Numerik',
                'stage_type': RecruitmentStage.StageType.CBT_EXAM,
                'exam': self.exam_a.id,
                'min_passing_percentage': '70.00',
            },
            format='json',
        )
        self.assertEqual(s1.status_code, 201)
        stage_1_id = s1.data['id']

        s2 = self.hr_client.post(
            f'/api/organizations/{self.org_a.id}/requisitions/{req_id}/stages/',
            data={
                'stage_order': 2,
                'name': 'Wawancara User',
                'stage_type': RecruitmentStage.StageType.INTERVIEW,
            },
            format='json',
        )
        self.assertEqual(s2.status_code, 201)
        stage_2_id = s2.data['id']

        # Cross-tenant exam on stage is rejected
        bad_exam = self.hr_client.post(
            f'/api/organizations/{self.org_a.id}/requisitions/{req_id}/stages/',
            data={
                'stage_order': 3,
                'name': 'Cross Tenant Exam',
                'exam': self.exam_b.id,
            },
            format='json',
        )
        self.assertEqual(bad_exam.status_code, 400)

        # Create candidate (auto-links existing user and assigns stage 1)
        cand_res = self.hr_client.post(
            f'/api/organizations/{self.org_a.id}/requisitions/{req_id}/candidates/',
            data={
                'full_name': 'Andi Pratama',
                'email': 'ANDI@example.com',
                'phone_number': '08123456789',
                'candidate_code': 'CAND-01',
                'source': 'Job Portal',
            },
            format='json',
        )
        self.assertEqual(cand_res.status_code, 201)
        cand_id = cand_res.data['id']
        self.assertEqual(cand_res.data['user'], self.existing_candidate_user.id)
        self.assertEqual(cand_res.data['current_stage'], stage_1_id)

        # Advance candidate to stage 2 & SHORTLISTED
        patch_cand = self.hr_client.patch(
            f'/api/organizations/{self.org_a.id}/requisitions/{req_id}/candidates/{cand_id}/',
            data={
                'current_stage': stage_2_id,
                'status': CandidateApplication.Status.SHORTLISTED,
            },
            format='json',
        )
        self.assertEqual(patch_cand.status_code, 200)
        self.assertEqual(patch_cand.data['status'], CandidateApplication.Status.SHORTLISTED)
        self.assertEqual(patch_cand.data['current_stage'], stage_2_id)
        self.assertTrue(
            AuditLog.objects.filter(
                action=AuditLog.Action.CANDIDATE_STAGE_UPDATED,
                target_id=str(cand_id),
            ).exists()
        )

    def test_rbac_and_cross_tenant_isolation_for_corporate_endpoints(self):
        req = JobRequisition.objects.create(
            organization=self.org_a,
            code='TECH-01',
            title='Teknisi Maintenance',
            status=JobRequisition.Status.OPEN,
        )

        # Non-HR org role (TEACHER) is blocked
        teacher_client = APIClient()
        teacher_client.force_authenticate(user=self.teacher_user)
        resp_teacher = teacher_client.get(f'/api/organizations/{self.org_a.id}/requisitions/')
        self.assertEqual(resp_teacher.status_code, 403)

        # HR from another org (org_b) is blocked from org_a requisitions
        other_client = APIClient()
        other_client.force_authenticate(user=self.other_hr)
        resp_other = other_client.get(
            f'/api/organizations/{self.org_a.id}/requisitions/{req.id}/'
        )
        self.assertEqual(resp_other.status_code, 403)

        # Cross-tenant requisition lookup under org_b returns 404
        resp_idor = other_client.get(
            f'/api/organizations/{self.org_b.id}/requisitions/{req.id}/'
        )
        self.assertEqual(resp_idor.status_code, 404)

    def test_candidate_csv_import_dry_run_and_commit(self):
        req = JobRequisition.objects.create(
            organization=self.org_a,
            code='QA-2026',
            title='Quality Assurance Staff',
            status=JobRequisition.Status.OPEN,
        )
        stage_1 = RecruitmentStage.objects.create(
            requisition=req,
            stage_order=1,
            name='Tes Logika',
        )

        # Template download works
        tpl = self.hr_client.get(
            f'/api/organizations/{self.org_a.id}/requisitions/{req.id}/candidates/import-template/'
        )
        self.assertEqual(tpl.status_code, 200)
        self.assertIn('full_name,email', tpl.content.decode('utf-8-sig'))

        csv_body = (
            'full_name,email,phone_number,candidate_code,source,notes\n'
            'Andi Pratama,andi@example.com,0811111111,C-001,Job Portal,Strong\n'
            'Budi Santoso,budi@example.com,0822222222,C-002,Referral,Ok\n'
            'Invalid Email,bukan-email,0833,C-003,Portal,\n'
            'Duplikat Andi,andi@example.com,0844,C-004,Portal,\n'
        ).encode('utf-8')

        # Dry run
        dry_res = self.hr_client.post(
            f'/api/organizations/{self.org_a.id}/requisitions/{req.id}/candidates/import/',
            data={
                'file': SimpleUploadedFile('kandidat.csv', csv_body, content_type='text/csv'),
                'dry_run': 'true',
            },
            format='multipart',
        )
        self.assertEqual(dry_res.status_code, 200)
        self.assertTrue(dry_res.data['dry_run'])
        self.assertEqual(dry_res.data['valid_rows'], 2)
        self.assertEqual(dry_res.data['failed_count'], 2)
        self.assertEqual(CandidateApplication.objects.filter(requisition=req).count(), 0)

        # Commit
        commit_res = self.hr_client.post(
            f'/api/organizations/{self.org_a.id}/requisitions/{req.id}/candidates/import/',
            data={
                'file': SimpleUploadedFile('kandidat.csv', csv_body, content_type='text/csv'),
                'dry_run': 'false',
            },
            format='multipart',
        )
        self.assertEqual(commit_res.status_code, 200)
        self.assertFalse(commit_res.data['dry_run'])
        self.assertEqual(commit_res.data['created_count'], 2)
        self.assertEqual(commit_res.data['failed_count'], 2)
        self.assertEqual(CandidateApplication.objects.filter(requisition=req).count(), 2)

        andi_app = CandidateApplication.objects.get(requisition=req, email='andi@example.com')
        self.assertEqual(andi_app.user_id, self.existing_candidate_user.id)
        self.assertEqual(andi_app.current_stage_id, stage_1.id)
        self.assertTrue(
            AuditLog.objects.filter(
                action=AuditLog.Action.CANDIDATES_IMPORTED,
                target_id=str(req.id),
            ).exists()
        )
