from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import AuditLog
from exams.models import AssessmentStatus, Exam, ExamVisibility
from exams.services import create_draft_revision, publish_assessment_revision
from organizations.models import Organization, OrganizationMember
from questions.models import ContentVisibility, Question
from questions.services.authoring import create_manual_question
from questions.services.review import (
    publish_question_version,
    review_question_version,
    submit_version_for_review,
)

from .models import (
    AssessmentInvitation,
    CandidateApplication,
    JobRequisition,
    RecruitmentStage,
)

User = get_user_model()


class CorporateInvitationFlowTests(TestCase):
    def setUp(self):
        self.org_a = Organization.objects.create(
            code='PT-ALPHA',
            name='PT Alpha Corp',
            org_type=Organization.OrgType.CORPORATE,
        )
        self.org_b = Organization.objects.create(
            code='PT-BETA',
            name='PT Beta Corp',
            org_type=Organization.OrgType.CORPORATE,
        )

        self.hr_user = User.objects.create_user(
            username='hr_alpha',
            email='hr@alpha.co.id',
            password='StrongPassword123!',
        )
        OrganizationMember.objects.create(
            organization=self.org_a,
            user=self.hr_user,
            role=OrganizationMember.Role.HR_RECRUITER,
        )

        self.other_hr = User.objects.create_user(
            username='hr_beta',
            email='hr@beta.co.id',
            password='StrongPassword123!',
        )
        OrganizationMember.objects.create(
            organization=self.org_b,
            user=self.other_hr,
            role=OrganizationMember.Role.HR_RECRUITER,
        )

        self.existing_user = User.objects.create_user(
            username='registered_cand',
            email='registered@example.com',
            password='StrongPassword123!',
        )

        # Create a published ORG_ONLY exam with 1 published question
        qv = create_manual_question(
            {
                'question_text': 'Berapakah 12 x 5?',
                'question_type': Question.QuestionType.SINGLE_CHOICE,
                'difficulty': Question.Difficulty.EASY,
                'options': [
                    {'option_text': '60', 'is_correct': True, 'order': 1},
                    {'option_text': '55', 'is_correct': False, 'order': 2},
                ],
            },
            author=self.hr_user,
            organization=self.org_a,
            visibility=ContentVisibility.ORG_PRIVATE,
        )
        submit_version_for_review(qv, actor=self.hr_user)
        review_question_version(
            qv,
            reviewer=self.hr_user,
            decision='APPROVED',
            comments='OK',
            scores={
                'content_accuracy': 5,
                'answer_key_accuracy': 5,
                'academic_relevance': 5,
                'language_clarity': 5,
                'ambiguity_score': 5,
                'difficulty_alignment': 5,
            },
            reference_verified=True,
        )
        publish_question_version(qv, actor=self.hr_user)

        self.exam = Exam.objects.create(
            title='Tes Numerik Operator',
            duration=30,
            is_free=False,  # Intentionally non-free to verify invitation bypasses B2C paywall
            organization=self.org_a,
            visibility=ExamVisibility.ORG_ONLY,
            assessment_status=AssessmentStatus.ORGANIZATION_CUSTOM,
        )
        draft = create_draft_revision(self.exam, created_by=self.hr_user)
        publish_assessment_revision(
            draft,
            item_specs=[{'question_version_id': qv.id, 'weight': '1'}],
        )

        self.requisition = JobRequisition.objects.create(
            organization=self.org_a,
            code='OP-2026',
            title='Operator Produksi',
            status=JobRequisition.Status.OPEN,
        )
        self.stage = RecruitmentStage.objects.create(
            requisition=self.requisition,
            stage_order=1,
            name='Tes Numerik Online',
            stage_type=RecruitmentStage.StageType.CBT_EXAM,
            exam=self.exam,
        )

        self.cand_new = CandidateApplication.objects.create(
            organization=self.org_a,
            requisition=self.requisition,
            full_name='Budi Pelamar Baru',
            email='budi.baru@example.com',
            phone_number='081234567890',
        )
        self.cand_existing = CandidateApplication.objects.create(
            organization=self.org_a,
            requisition=self.requisition,
            full_name='Dewi Sudah Terdaftar',
            email='registered@example.com',
        )

        self.hr_client = APIClient()
        self.hr_client.force_authenticate(user=self.hr_user)

    def test_external_candidate_invitation_flow_auto_provisions_and_isolates_org_access(self):
        mail.outbox.clear()
        create_res = self.hr_client.post(
            f'/api/organizations/{self.org_a.id}/requisitions/{self.requisition.id}/invitations/',
            data={
                'stage_id': self.stage.id,
                'application_ids': [self.cand_new.id],
                'expires_in_hours': 48,
                'send_email': True,
            },
            format='json',
        )
        self.assertEqual(create_res.status_code, 201)
        self.assertEqual(len(create_res.data), 1)
        token = create_res.data[0]['token']
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn(token, mail.outbox[0].body)

        self.cand_new.refresh_from_db()
        self.assertEqual(self.cand_new.status, CandidateApplication.Status.INVITED)
        self.assertTrue(
            AuditLog.objects.filter(action=AuditLog.Action.INVITATION_CREATED).exists()
        )

        # Public preview marks OPENED
        anon_client = APIClient()
        preview = anon_client.get(f'/api/invitations/{token}/')
        self.assertEqual(preview.status_code, 200)
        self.assertEqual(preview.data['status'], AssessmentInvitation.Status.OPENED)
        self.assertFalse(preview.data['requires_login'])
        self.assertEqual(preview.data['exam_id'], self.exam.id)

        # Start attempt as brand-new candidate -> auto-provisions Participant + JWT
        start_res = anon_client.post(f'/api/invitations/{token}/start/')
        self.assertEqual(start_res.status_code, 200)
        self.assertTrue(start_res.data['created'])
        self.assertIn('access', start_res.data)
        self.assertIn('refresh', start_res.data)
        attempt_id = start_res.data['attempt']['id']
        access_token = start_res.data['access']

        # Candidate can read ORG_ONLY exam detail & attempt questions via JWT
        cand_client = APIClient()
        cand_client.credentials(HTTP_AUTHORIZATION=f'Bearer {access_token}')

        exam_detail = cand_client.get(f'/api/exams/{self.exam.id}/')
        self.assertEqual(exam_detail.status_code, 200)
        questions_res = cand_client.get(f'/api/attempts/{attempt_id}/questions/')
        self.assertEqual(questions_res.status_code, 200)
        self.assertEqual(len(questions_res.data), 1)

        # Candidate is NOT an OrganizationMember and cannot access org portal endpoints
        self.assertFalse(
            OrganizationMember.objects.filter(
                organization=self.org_a,
                user__email='budi.baru@example.com',
            ).exists()
        )
        org_portal = cand_client.get(f'/api/organizations/{self.org_a.id}/')
        self.assertEqual(org_portal.status_code, 403)

        # Resuming via the same token while authenticated returns the same attempt
        resume_res = cand_client.post(f'/api/invitations/{token}/start/')
        self.assertEqual(resume_res.status_code, 200)
        self.assertFalse(resume_res.data['created'])
        self.assertEqual(resume_res.data['attempt']['id'], attempt_id)

        # Submit attempt -> invitation syncs to COMPLETED and cannot restart
        submit_res = cand_client.post(f'/api/attempts/{attempt_id}/submit/')
        self.assertEqual(submit_res.status_code, 200)

        after_submit = anon_client.get(f'/api/invitations/{token}/')
        self.assertEqual(after_submit.status_code, 200)
        self.assertEqual(after_submit.data['status'], AssessmentInvitation.Status.COMPLETED)

        blocked_restart = cand_client.post(f'/api/invitations/{token}/start/')
        self.assertEqual(blocked_restart.status_code, 400)

    def test_existing_registered_user_requires_login_preventing_takeover(self):
        create_res = self.hr_client.post(
            f'/api/organizations/{self.org_a.id}/requisitions/{self.requisition.id}/invitations/',
            data={
                'stage_id': self.stage.id,
                'application_id': self.cand_existing.id,
                'expires_in_hours': 24,
            },
            format='json',
        )
        self.assertEqual(create_res.status_code, 201)
        token = create_res.data[0]['token']

        anon_client = APIClient()
        preview = anon_client.get(f'/api/invitations/{token}/')
        self.assertEqual(preview.status_code, 200)
        self.assertTrue(preview.data['requires_login'])

        # Unauthenticated start is rejected with 401
        unauth_start = anon_client.post(f'/api/invitations/{token}/start/')
        self.assertEqual(unauth_start.status_code, 401)
        self.assertTrue(unauth_start.data['requires_login'])

        # Authenticated matching user succeeds
        reg_client = APIClient()
        reg_client.force_authenticate(user=self.existing_user)
        auth_start = reg_client.post(f'/api/invitations/{token}/start/')
        self.assertEqual(auth_start.status_code, 200)
        self.assertEqual(auth_start.data['attempt']['participant_id'], self.existing_user.id)

    def test_invitation_expiry_resend_revoke_and_cross_tenant_isolation(self):
        inv = AssessmentInvitation.objects.create(
            organization=self.org_a,
            application=self.cand_new,
            stage=self.stage,
            exam=self.exam,
            expires_at=timezone.now() - timedelta(hours=1),
        )

        # Expired link cannot be started
        anon_client = APIClient()
        expired_start = anon_client.post(f'/api/invitations/{inv.token}/start/')
        self.assertEqual(expired_start.status_code, 400)
        inv.refresh_from_db()
        self.assertEqual(inv.status, AssessmentInvitation.Status.EXPIRED)

        # Resend revives expiration
        mail.outbox.clear()
        resend_res = self.hr_client.post(
            f'/api/organizations/{self.org_a.id}/invitations/{inv.id}/resend/',
            data={'expires_in_hours': 24, 'send_email': True},
            format='json',
        )
        self.assertEqual(resend_res.status_code, 200)
        self.assertEqual(resend_res.data['status'], AssessmentInvitation.Status.PENDING)
        self.assertEqual(len(mail.outbox), 1)

        # Cross-tenant HR cannot revoke org_a invitation
        other_client = APIClient()
        other_client.force_authenticate(user=self.other_hr)
        idor_revoke = other_client.post(
            f'/api/organizations/{self.org_b.id}/invitations/{inv.id}/revoke/',
            data={'reason': 'Unauthorized'},
            format='json',
        )
        self.assertEqual(idor_revoke.status_code, 404)

        # Org A HR revokes invitation
        revoke_res = self.hr_client.post(
            f'/api/organizations/{self.org_a.id}/invitations/{inv.id}/revoke/',
            data={'reason': 'Kandidat mengundurkan diri'},
            format='json',
        )
        self.assertEqual(revoke_res.status_code, 200)
        self.assertEqual(revoke_res.data['status'], AssessmentInvitation.Status.REVOKED)
        self.assertTrue(
            AuditLog.objects.filter(
                action=AuditLog.Action.INVITATION_REVOKED,
                target_id=str(inv.id),
            ).exists()
        )

        # Revoked link cannot be started
        revoked_start = anon_client.post(f'/api/invitations/{inv.token}/start/')
        self.assertEqual(revoked_start.status_code, 400)
