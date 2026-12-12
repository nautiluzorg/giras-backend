from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient

from attempts.services import save_attempt_response, start_or_resume_attempt, submit_attempt
from corporate.invitation_service import create_invitations, start_invitation_attempt
from corporate.models import (
    CandidateApplication,
    JobRequisition,
    RecruitmentStage,
    RequisitionCompetencyTarget,
)
from exams.models import AssessmentStatus, Exam, ExamVisibility
from exams.services import create_draft_revision, publish_assessment_revision
from organizations.models import Organization, OrganizationMember
from questions.models import Competency, ContentVisibility, Question
from questions.services.authoring import create_manual_question
from questions.services.review import (
    publish_question_version,
    review_question_version,
    submit_version_for_review,
)
from training.analytics_service import issue_internal_certificates
from training.models import TrainingEnrollment, TrainingModule, TrainingProgram

User = get_user_model()


class Phase3SecurityAndScalingTests(TestCase):
    """Cross-tenant IDOR matrix, role isolation, instant revocation & O(1) query scaling (Task 3.6)."""

    def setUp(self):
        self.org_a = Organization.objects.create(
            code='SEC-CORP-A',
            name='PT Security Alpha',
            org_type=Organization.OrgType.CORPORATE,
        )
        self.org_b = Organization.objects.create(
            code='SEC-CORP-B',
            name='PT Security Beta',
            org_type=Organization.OrgType.CORPORATE,
        )

        self.hr_a = self._make_member('sec_hr_a', self.org_a, OrganizationMember.Role.HR_RECRUITER)
        self.trainer_a = self._make_member('sec_trn_a', self.org_a, OrganizationMember.Role.TRAINER)
        self.student_a = self._make_member('sec_stu_a', self.org_a, OrganizationMember.Role.STUDENT)
        self.proctor_a = self._make_member('sec_prc_a', self.org_a, OrganizationMember.Role.PROCTOR)

        self.hr_b = self._make_member('sec_hr_b', self.org_b, OrganizationMember.Role.HR_RECRUITER)
        self.trainer_b = self._make_member('sec_trn_b', self.org_b, OrganizationMember.Role.TRAINER)
        self.student_b = self._make_member('sec_stu_b', self.org_b, OrganizationMember.Role.STUDENT)

        self.comp = Competency.objects.create(code='SEC-COMP', name='Security Competency')
        self.exam_a = self._create_org_exam(self.org_a, self.hr_a, 'Exam Alpha')
        self.exam_a2 = self._create_org_exam(self.org_a, self.trainer_a, 'Exam Alpha Post')

        # Corporate resources in Org A
        self.req_a = JobRequisition.objects.create(
            organization=self.org_a,
            code='REQ-SEC-01',
            title='Security Analyst',
            status=JobRequisition.Status.OPEN,
        )
        self.stage_a = RecruitmentStage.objects.create(
            requisition=self.req_a,
            stage_order=1,
            name='CBT Security',
            stage_type=RecruitmentStage.StageType.CBT_EXAM,
            exam=self.exam_a,
        )
        self.target_a = RequisitionCompetencyTarget.objects.create(
            requisition=self.req_a,
            competency=self.comp,
            target_percentage=Decimal('70.00'),
            weight=Decimal('1.00'),
        )
        self.cand_a = CandidateApplication.objects.create(
            organization=self.org_a,
            requisition=self.req_a,
            full_name='Kandidat Alpha',
            email='cand_alpha@example.com',
            current_stage=self.stage_a,
        )
        self.inv_a = create_invitations(
            stage=self.stage_a,
            applications=[self.cand_a],
            expires_at=timezone.now() + timedelta(hours=24),
            actor=self.hr_a,
        )[0]

        # Training resources in Org A
        self.prog_a = TrainingProgram.objects.create(
            organization=self.org_a,
            code='TRN-SEC-01',
            title='Training Security Alpha',
            status=TrainingProgram.Status.ACTIVE,
            pre_test_exam=self.exam_a,
            post_test_exam=self.exam_a2,
            passing_percentage=Decimal('70.00'),
        )
        self.mod_a = TrainingModule.objects.create(
            program=self.prog_a,
            module_order=1,
            title='Modul 1',
            module_type=TrainingModule.ModuleType.QUIZ,
            exam=self.exam_a,
        )
        self.enr_a = TrainingEnrollment.objects.create(
            organization=self.org_a,
            program=self.prog_a,
            user=self.student_a,
        )
        self.cert_a = issue_internal_certificates(
            self.prog_a,
            enrollment_ids=[self.enr_a.id],
            force=True,
            actor=self.trainer_a,
        )['certificates'][0]

    def _make_member(self, username: str, org: Organization, role: str):
        user = User.objects.create_user(
            username=username,
            email=f'{username}@example.com',
            password='StrongPassword123!',
        )
        OrganizationMember.objects.create(organization=org, user=user, role=role)
        return user

    def _create_org_exam(self, org: Organization, author, title: str) -> Exam:
        qv = create_manual_question(
            {
                'question_text': f'Soal untuk {title}',
                'question_type': Question.QuestionType.SINGLE_CHOICE,
                'difficulty': Question.Difficulty.EASY,
                'competency_ids': [self.comp.id],
                'options': [
                    {'option_text': 'Benar', 'is_correct': True, 'order': 1},
                    {'option_text': 'Salah', 'is_correct': False, 'order': 2},
                ],
            },
            author=author,
            organization=org,
            visibility=ContentVisibility.ORG_PRIVATE,
        )
        submit_version_for_review(qv, actor=author)
        review_question_version(
            qv,
            reviewer=author,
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
        publish_question_version(qv, actor=author)
        exam = Exam.objects.create(
            title=title,
            duration=30,
            is_free=True,
            organization=org,
            visibility=ExamVisibility.ORG_ONLY,
            assessment_status=AssessmentStatus.ORGANIZATION_CUSTOM,
        )
        draft = create_draft_revision(exam, created_by=author)
        publish_assessment_revision(draft, item_specs=[{'question_version_id': qv.id, 'weight': '1'}])
        return exam

    def test_phase3_cross_tenant_idor_and_role_isolation_matrix(self):
        client = APIClient()

        corporate_endpoints = [
            ('get', f'/api/organizations/{self.org_a.id}/requisitions/'),
            ('get', f'/api/organizations/{self.org_a.id}/requisitions/{self.req_a.id}/'),
            ('get', f'/api/organizations/{self.org_a.id}/requisitions/{self.req_a.id}/stages/'),
            ('get', f'/api/organizations/{self.org_a.id}/requisitions/{self.req_a.id}/candidates/'),
            ('get', f'/api/organizations/{self.org_a.id}/requisitions/{self.req_a.id}/invitations/'),
            ('get', f'/api/organizations/{self.org_a.id}/requisitions/{self.req_a.id}/competencies/'),
            ('get', f'/api/organizations/{self.org_a.id}/requisitions/{self.req_a.id}/hr-report/'),
            ('get', f'/api/organizations/{self.org_a.id}/requisitions/{self.req_a.id}/hr-report/export-csv/'),
            ('post', f'/api/organizations/{self.org_a.id}/invitations/{self.inv_a.id}/revoke/'),
        ]
        training_mgmt_endpoints = [
            ('get', f'/api/organizations/{self.org_a.id}/trainings/'),
            ('get', f'/api/organizations/{self.org_a.id}/trainings/{self.prog_a.id}/'),
            ('get', f'/api/organizations/{self.org_a.id}/trainings/{self.prog_a.id}/modules/'),
            ('get', f'/api/organizations/{self.org_a.id}/trainings/{self.prog_a.id}/enrollments/'),
            ('get', f'/api/organizations/{self.org_a.id}/trainings/{self.prog_a.id}/analytics/'),
            ('get', f'/api/organizations/{self.org_a.id}/trainings/{self.prog_a.id}/analytics/export-csv/'),
            ('get', f'/api/organizations/{self.org_a.id}/trainings/{self.prog_a.id}/certificates/'),
            ('post', f'/api/organizations/{self.org_a.id}/certificates/{self.cert_a.id}/revoke/'),
        ]
        training_member_endpoints = [
            ('get', f'/api/organizations/{self.org_a.id}/my-trainings/'),
            ('get', f'/api/organizations/{self.org_a.id}/my-certificates/'),
        ]

        # 1. Cross-tenant Org B users denied everywhere on Org A
        for cross_user in (self.hr_b, self.trainer_b, self.student_b):
            client.force_authenticate(user=cross_user)
            for method, url in corporate_endpoints + training_mgmt_endpoints + training_member_endpoints:
                res = getattr(client, method)(url)
                self.assertIn(
                    res.status_code,
                    (403, 404),
                    f'Cross-tenant leak for {cross_user.username} on {method.upper()} {url}: {res.status_code}',
                )

        # 2. Cross-tenant IDOR via Org B's own URL prefix targeting Org A's object IDs -> 404
        client.force_authenticate(user=self.hr_b)
        for method, url in [
            ('get', f'/api/organizations/{self.org_b.id}/requisitions/{self.req_a.id}/'),
            ('get', f'/api/organizations/{self.org_b.id}/requisitions/{self.req_a.id}/hr-report/'),
            ('post', f'/api/organizations/{self.org_b.id}/invitations/{self.inv_a.id}/revoke/'),
        ]:
            self.assertEqual(getattr(client, method)(url).status_code, 404)

        client.force_authenticate(user=self.trainer_b)
        for method, url in [
            ('get', f'/api/organizations/{self.org_b.id}/trainings/{self.prog_a.id}/'),
            ('get', f'/api/organizations/{self.org_b.id}/trainings/{self.prog_a.id}/analytics/'),
            ('post', f'/api/organizations/{self.org_b.id}/certificates/{self.cert_a.id}/revoke/'),
        ]:
            self.assertEqual(getattr(client, method)(url).status_code, 404)

        # 3. Role isolation inside Org A
        client.force_authenticate(user=self.trainer_a)
        for method, url in corporate_endpoints:
            self.assertEqual(getattr(client, method)(url).status_code, 403)

        client.force_authenticate(user=self.hr_a)
        for method, url in training_mgmt_endpoints:
            self.assertEqual(getattr(client, method)(url).status_code, 403)

        for non_mgmt in (self.student_a, self.proctor_a):
            client.force_authenticate(user=non_mgmt)
            for method, url in corporate_endpoints + training_mgmt_endpoints:
                self.assertEqual(getattr(client, method)(url).status_code, 403)

        # 4. Instant revocation of active membership immediately blocks access
        OrganizationMember.objects.filter(organization=self.org_a, user=self.hr_a).update(
            is_active=False
        )
        client.force_authenticate(user=self.hr_a)
        self.assertEqual(
            client.get(f'/api/organizations/{self.org_a.id}/requisitions/').status_code,
            403,
        )

    def _complete_candidate_batch(self, start_idx: int, count: int):
        for i in range(start_idx, start_idx + count):
            app = CandidateApplication.objects.create(
                organization=self.org_a,
                requisition=self.req_a,
                full_name=f'Kandidat Scale {i}',
                email=f'scale_cand_{i}@example.com',
                current_stage=self.stage_a,
            )
            inv = create_invitations(
                stage=self.stage_a,
                applications=[app],
                expires_at=timezone.now() + timedelta(hours=24),
                actor=self.hr_a,
            )[0]
            started = start_invitation_attempt(inv.token)
            att = started['attempt']
            item = att.assessment_revision.items.prefetch_related('options').first()
            opt = next(o for o in item.options.all() if o.is_correct_snapshot)
            save_attempt_response(att, item_id=item.id, selected_option_id=opt.id)
            submit_attempt(att)

    def _complete_training_batch(self, start_idx: int, count: int):
        for i in range(start_idx, start_idx + count):
            u = self._make_member(f'scale_trn_stu_{i}', self.org_a, OrganizationMember.Role.STUDENT)
            TrainingEnrollment.objects.create(
                organization=self.org_a,
                program=self.prog_a,
                user=u,
            )
            for exam in (self.exam_a, self.exam_a2):
                att, _ = start_or_resume_attempt(exam, participant_id=u.id, user=u, resume_if_active=True)
                item = att.assessment_revision.items.prefetch_related('options').first()
                opt = next(o for o in item.options.all() if o.is_correct_snapshot)
                save_attempt_response(att, item_id=item.id, selected_option_id=opt.id)
                submit_attempt(att)

    def test_phase3_anti_n_plus_one_query_scaling(self):
        client = APIClient()

        # 1. HR Report O(1) query scaling (3 vs 10 candidates)
        self._complete_candidate_batch(1, 3)
        client.force_authenticate(user=self.hr_a)
        hr_url = f'/api/organizations/{self.org_a.id}/requisitions/{self.req_a.id}/hr-report/'
        with CaptureQueriesContext(connection) as ctx_small:
            res_small = client.get(hr_url)
        self.assertEqual(res_small.status_code, 200)

        self._complete_candidate_batch(4, 7)
        with CaptureQueriesContext(connection) as ctx_large:
            res_large = client.get(hr_url)
        self.assertEqual(res_large.status_code, 200)
        self.assertLessEqual(
            abs(len(ctx_large) - len(ctx_small)),
            1,
            f'HR Report N+1 detected: {len(ctx_small)} queries (small) vs {len(ctx_large)} (large)',
        )

        # 2. Training Learning Gain Analytics O(1) query scaling (3 vs 10 enrollments)
        self._complete_training_batch(1, 3)
        client.force_authenticate(user=self.trainer_a)
        an_url = f'/api/organizations/{self.org_a.id}/trainings/{self.prog_a.id}/analytics/'
        # Warm link sync once
        self.assertEqual(client.get(an_url).status_code, 200)
        with CaptureQueriesContext(connection) as ctx_an_small:
            res_an_small = client.get(an_url)
        self.assertEqual(res_an_small.status_code, 200)

        self._complete_training_batch(4, 7)
        self.assertEqual(client.get(an_url).status_code, 200)
        with CaptureQueriesContext(connection) as ctx_an_large:
            res_an_large = client.get(an_url)
        self.assertEqual(res_an_large.status_code, 200)
        self.assertLessEqual(
            abs(len(ctx_an_large) - len(ctx_an_small)),
            1,
            f'Training Analytics N+1 detected: {len(ctx_an_small)} vs {len(ctx_an_large)}',
        )

        # 3. My-Trainings O(1) query scaling (1 vs 5 programs)
        client.force_authenticate(user=self.student_a)
        my_url = f'/api/organizations/{self.org_a.id}/my-trainings/'
        with CaptureQueriesContext(connection) as ctx_my_small:
            res_my_small = client.get(my_url)
        self.assertEqual(res_my_small.status_code, 200)

        for idx in range(2, 6):
            p = TrainingProgram.objects.create(
                organization=self.org_a,
                code=f'TRN-SCALE-{idx}',
                title=f'Scale Program {idx}',
                status=TrainingProgram.Status.ACTIVE,
                pre_test_exam=self.exam_a,
                post_test_exam=self.exam_a2,
            )
            TrainingModule.objects.create(
                program=p,
                module_order=1,
                title='Mod 1',
                exam=self.exam_a,
            )
            TrainingEnrollment.objects.create(
                organization=self.org_a,
                program=p,
                user=self.student_a,
            )

        with CaptureQueriesContext(connection) as ctx_my_large:
            res_my_large = client.get(my_url)
        self.assertEqual(res_my_large.status_code, 200)
        self.assertEqual(len(res_my_large.data), 5)
        self.assertLessEqual(
            abs(len(ctx_my_large) - len(ctx_my_small)),
            1,
            f'My-Trainings N+1 detected: {len(ctx_my_small)} vs {len(ctx_my_large)}',
        )
