"""Phase 2 Hardening Tests: Cross-Tenant IDOR Matrix, Instant Revocation, Privacy & Anti-N+1 (Task 2.8)."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.services import get_or_create_profile
from attempts.models import AttemptResponse
from attempts.services import save_attempt_response, start_or_resume_attempt, submit_attempt
from billing.models import OrganizationSubscription, SubscriptionPlan
from config.permissions import ROLE_ADMIN, ROLE_PARTICIPANT, assign_role, ensure_default_roles
from exams.models import AssessmentStatus, Exam, ExamSession, ExamVisibility
from exams.services import create_draft_revision, publish_assessment_revision
from organizations.models import ClassGroup, Organization, OrganizationBranch, OrganizationMember
from organizations.services import (
    add_or_update_member,
    assign_member_to_class_group,
    create_organization,
)
from questions.models import ContentVisibility, QuestionBank, QuestionStimulus
from questions.services.authoring import create_manual_question
from questions.services.review import (
    publish_question_version,
    review_question_version,
    submit_version_for_review,
)

User = get_user_model()


def _make_published_question(
    author,
    *,
    code: str,
    text: str,
    question_type: str = 'SINGLE_CHOICE',
    organization: Organization | None = None,
    visibility: str = ContentVisibility.ORG_PRIVATE,
):
    payload = {
        'code': code,
        'question_text': text,
        'question_type': question_type,
        'difficulty': 'MEDIUM',
    }
    if question_type == 'SINGLE_CHOICE':
        payload['options'] = [
            {'option_text': 'Benar', 'is_correct': True},
            {'option_text': 'Salah', 'is_correct': False},
        ]
    qv = create_manual_question(
        payload,
        author=author,
        organization=organization,
        visibility=visibility,
    )
    submit_version_for_review(qv, actor=author)
    review_question_version(qv, reviewer=author, decision='APPROVED')
    return publish_question_version(qv, actor=author)


class Phase2SecurityHardeningTests(TestCase):
    def setUp(self):
        cache.clear()
        ensure_default_roles()
        self.client = APIClient()

        self.plat_admin = User.objects.create_user(
            username='sec_plat_admin',
            email='sec_plat@giras.id',
            password='StrongPassword123!',
        )
        assign_role(self.plat_admin, ROLE_ADMIN)

        self.org_a_admin = User.objects.create_user(
            username='sec_admin_a',
            email='admin_a@sec-a.sch.id',
            password='StrongPassword123!',
        )
        self.org_a_teacher = User.objects.create_user(
            username='sec_teacher_a',
            email='teacher_a@sec-a.sch.id',
            password='StrongPassword123!',
        )
        self.org_a_student_1 = User.objects.create_user(
            username='sec_student_a1',
            email='a1@sec-a.sch.id',
            password='StrongPassword123!',
        )
        self.org_a_student_2 = User.objects.create_user(
            username='sec_student_a2',
            email='a2@sec-a.sch.id',
            password='StrongPassword123!',
        )

        self.org_b_admin = User.objects.create_user(
            username='sec_admin_b',
            email='admin_b@sec-b.sch.id',
            password='StrongPassword123!',
        )
        self.outsider = User.objects.create_user(
            username='sec_outsider',
            email='outsider@example.com',
            password='StrongPassword123!',
        )
        assign_role(self.outsider, ROLE_PARTICIPANT)

        self.org_a = create_organization(
            code='SEC-ORG-A',
            name='SMA Security A',
            org_type=Organization.OrgType.SCHOOL,
            owner_user=self.org_a_admin,
            actor=self.plat_admin,
        )
        self.org_b = create_organization(
            code='SEC-ORG-B',
            name='Bimbel Security B',
            org_type=Organization.OrgType.BIMBEL,
            owner_user=self.org_b_admin,
            actor=self.plat_admin,
        )

        self.branch_a = OrganizationBranch.objects.create(
            organization=self.org_a,
            code='CAB-A1',
            name='Kampus Utama A',
        )
        self.class_a = ClassGroup.objects.create(
            organization=self.org_a,
            branch=self.branch_a,
            code='XII-SEC-A',
            name='XII IPA A',
            academic_year='2026/2027',
        )

        self.member_a_teacher, _ = add_or_update_member(
            organization=self.org_a,
            user=self.org_a_teacher,
            role=OrganizationMember.Role.TEACHER,
            branch=self.branch_a,
            actor=self.org_a_admin,
        )
        self.member_a_s1, _ = add_or_update_member(
            organization=self.org_a,
            user=self.org_a_student_1,
            role=OrganizationMember.Role.STUDENT,
            branch=self.branch_a,
            member_code='NIS-A1',
            actor=self.org_a_admin,
        )
        self.member_a_s2, _ = add_or_update_member(
            organization=self.org_a,
            user=self.org_a_student_2,
            role=OrganizationMember.Role.STUDENT,
            branch=self.branch_a,
            member_code='NIS-A2',
            actor=self.org_a_admin,
        )
        assign_member_to_class_group(class_group=self.class_a, member=self.member_a_s1)
        assign_member_to_class_group(class_group=self.class_a, member=self.member_a_s2)

        # Private question bank, stimulus, MC + Essay questions in Org A
        self.bank_a = QuestionBank.objects.create(
            code='SEC-BANK-A',
            name='Bank Rahasia A',
            organization=self.org_a,
            visibility=ContentVisibility.ORG_PRIVATE,
        )
        self.stim_a = QuestionStimulus.objects.create(
            title='Wacana Rahasia A',
            content='Teks internal Org A.',
            organization=self.org_a,
            visibility=ContentVisibility.ORG_PRIVATE,
        )
        self.qv_mc_a = _make_published_question(
            self.org_a_admin,
            code='SEC-A-MC1',
            text='Soal PG rahasia Org A',
            question_type='SINGLE_CHOICE',
            organization=self.org_a,
            visibility=ContentVisibility.ORG_PRIVATE,
        )
        self.qv_essay_a = _make_published_question(
            self.org_a_admin,
            code='SEC-A-ESSAY1',
            text='Jelaskan jawaban uraian rahasia Org A',
            question_type='ESSAY',
            organization=self.org_a,
            visibility=ContentVisibility.ORG_PRIVATE,
        )

        # ORG_ONLY exam + published revision + session
        self.exam_a = Exam.objects.create(
            title='Ujian Internal Rahasia A',
            duration=60,
            is_active=True,
            is_free=True,
            organization=self.org_a,
            visibility=ExamVisibility.ORG_ONLY,
            assessment_status=AssessmentStatus.INSTITUTIONAL_INTERNAL,
        )
        draft_rev = create_draft_revision(self.exam_a, created_by=self.org_a_admin)
        self.rev_a = publish_assessment_revision(
            draft_rev,
            item_specs=[
                {'question_version_id': self.qv_mc_a.id, 'weight': '10.000'},
                {'question_version_id': self.qv_essay_a.id, 'weight': '10.000'},
            ],
        )
        now = timezone.now()
        self.session_a = ExamSession.objects.create(
            exam=self.exam_a,
            organization=self.org_a,
            title='Sesi Ujian A',
            code='SES-SEC-A',
            starts_at=now - timedelta(minutes=10),
            ends_at=now + timedelta(hours=2),
            created_by=self.org_a_admin,
        )
        self.session_a.target_class_groups.add(self.class_a)

        # Student 1 completes attempt (submitted), Student 2 keeps attempt IN_PROGRESS
        self.attempt_s1, _ = start_or_resume_attempt(
            self.exam_a,
            participant_id=self.org_a_student_1.id,
            user=self.org_a_student_1,
            session_id=self.session_a.id,
        )
        items = list(self.rev_a.items.prefetch_related('options').order_by('question_order'))
        correct_opt = next(o for o in items[0].options.all() if o.is_correct_snapshot)
        save_attempt_response(
            self.attempt_s1,
            item_id=items[0].id,
            selected_option_id=correct_opt.id,
        )
        self.essay_resp_s1 = save_attempt_response(
            self.attempt_s1,
            item_id=items[1].id,
            answer_text='Jawaban uraian siswa A1.',
        )
        submit_attempt(self.attempt_s1)

        self.attempt_s2, _ = start_or_resume_attempt(
            self.exam_a,
            participant_id=self.org_a_student_2.id,
            user=self.org_a_student_2,
            session_id=self.session_a.id,
        )

        # Subscription for Org A
        plan = SubscriptionPlan.objects.create(
            code='SEC-PLAN',
            name='Plan Security',
            max_active_participants=100,
            max_staff_admins=10,
            max_exams=20,
        )
        OrganizationSubscription.objects.create(
            organization=self.org_a,
            plan=plan,
            status=OrganizationSubscription.Status.ACTIVE,
            starts_at=now - timedelta(days=1),
            ends_at=now + timedelta(days=90),
            created_by=self.plat_admin,
        )

    def test_cross_tenant_idor_matrix_all_phase2_endpoints(self):
        # 1) Org B Admin hitting Org A URLs directly -> strictly 403 Forbidden
        self.client.force_authenticate(user=self.org_b_admin)
        org_a_direct_gets = [
            f'/api/organizations/{self.org_a.id}/',
            f'/api/organizations/{self.org_a.id}/branches/',
            f'/api/organizations/{self.org_a.id}/members/',
            f'/api/organizations/{self.org_a.id}/classes/',
            f'/api/organizations/{self.org_a.id}/question-banks/',
            f'/api/organizations/{self.org_a.id}/stimuli/',
            f'/api/organizations/{self.org_a.id}/questions/',
            f'/api/organizations/{self.org_a.id}/exams/',
            f'/api/organizations/{self.org_a.id}/exams/{self.exam_a.id}/sessions/',
            f'/api/organizations/{self.org_a.id}/sessions/{self.session_a.id}/monitor/',
            f'/api/organizations/{self.org_a.id}/grading-queue/',
            f'/api/organizations/{self.org_a.id}/sessions/{self.session_a.id}/grading-queue/',
            f'/api/organizations/{self.org_a.id}/reports/overview/',
            f'/api/organizations/{self.org_a.id}/reports/ranking/',
            f'/api/organizations/{self.org_a.id}/reports/students/{self.org_a_student_1.id}/',
            f'/api/organizations/{self.org_a.id}/sessions/{self.session_a.id}/export-csv/',
            f'/api/organizations/{self.org_a.id}/subscription/',
        ]
        for url in org_a_direct_gets:
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 403, f'Expected 403 for {url}, got {resp.status_code}')

        # 2) Cross-tenant object ID injection via Org B URLs -> strictly 404 Not Found
        org_b_id_injection_gets = [
            f'/api/organizations/{self.org_b.id}/question-banks/{self.bank_a.id}/',
            f'/api/organizations/{self.org_b.id}/questions/versions/{self.qv_mc_a.id}/',
            f'/api/organizations/{self.org_b.id}/exams/{self.exam_a.id}/',
            f'/api/organizations/{self.org_b.id}/sessions/{self.session_a.id}/',
            f'/api/organizations/{self.org_b.id}/sessions/{self.session_a.id}/monitor/',
            f'/api/organizations/{self.org_b.id}/sessions/{self.session_a.id}/grading-queue/',
            f'/api/organizations/{self.org_b.id}/reports/students/{self.org_a_student_1.id}/',
            f'/api/organizations/{self.org_b.id}/sessions/{self.session_a.id}/export-csv/',
        ]
        for url in org_b_id_injection_gets:
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 404, f'Expected 404 for {url}, got {resp.status_code}')

        org_b_id_injection_patches = [
            (f'/api/organizations/{self.org_b.id}/branches/{self.branch_a.id}/', {'name': 'Hijack'}),
            (f'/api/organizations/{self.org_b.id}/members/{self.member_a_s1.id}/', {'role': 'ORG_ADMIN'}),
            (f'/api/organizations/{self.org_b.id}/classes/{self.class_a.id}/', {'name': 'Hijack'}),
            (f'/api/organizations/{self.org_b.id}/stimuli/{self.stim_a.id}/', {'title': 'Hijack'}),
        ]
        for url, payload in org_b_id_injection_patches:
            resp = self.client.patch(url, payload, format='json')
            self.assertEqual(resp.status_code, 404, f'Expected 404 for PATCH {url}, got {resp.status_code}')

        # Cross-tenant POST mutations via Org B URLs targeting Org A attempts/responses -> 404
        self.assertEqual(
            self.client.post(
                f'/api/organizations/{self.org_b.id}/attempts/{self.attempt_s2.id}/extend-time/',
                {'minutes': 10, 'reason': 'Cross tenant attempt hijack'},
                format='json',
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                f'/api/organizations/{self.org_b.id}/attempts/{self.attempt_s2.id}/force-submit/',
                {'reason': 'Cross tenant force submit hijack'},
                format='json',
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                f'/api/organizations/{self.org_b.id}/attempts/{self.attempt_s1.id}/responses/{self.essay_resp_s1.id}/grade/',
                {'score': '5.000', 'grading_notes': 'Tamper'},
                format='json',
            ).status_code,
            404,
        )

        # 3) Global endpoints cannot leak ORG_ONLY exam, leaderboard, start, or attempt result
        for intruder in (self.org_b_admin, self.outsider):
            self.client.force_authenticate(user=intruder)
            self.assertEqual(
                self.client.get(f'/api/exams/{self.exam_a.id}/').status_code,
                404,
            )
            self.assertEqual(
                self.client.get(f'/api/exams/{self.exam_a.id}/leaderboard/').status_code,
                404,
            )
            self.assertEqual(
                self.client.post(
                    f'/api/attempts/exams/{self.exam_a.id}/start/',
                    {'exam_session_id': self.session_a.id},
                    format='json',
                ).status_code,
                403,
            )
            self.assertEqual(
                self.client.get(f'/api/attempts/{self.attempt_s1.id}/result/').status_code,
                403,
            )

    def test_leaderboard_privacy_and_instant_access_revocation(self):
        # Student 1 opts out of public ranking
        profile_s1 = get_or_create_profile(self.org_a_student_1)
        profile_s1.allow_public_ranking = False
        profile_s1.save(update_fields=['allow_public_ranking', 'updated_at'])

        # Org A Staff warms cache and sees real identity
        self.client.force_authenticate(user=self.org_a_admin)
        staff_lb = self.client.get(f'/api/exams/{self.exam_a.id}/leaderboard/')
        self.assertEqual(staff_lb.status_code, 200)
        self.assertEqual(len(staff_lb.data), 1)
        self.assertEqual(staff_lb.data[0]['username'], self.org_a_student_1.username)
        self.assertEqual(staff_lb.data[0]['participant_id'], self.org_a_student_1.id)

        # Peer student in Org A hits warm cache -> sees anonymized entry (no leak!)
        self.client.force_authenticate(user=self.org_a_student_2)
        peer_lb = self.client.get(f'/api/exams/{self.exam_a.id}/leaderboard/')
        self.assertEqual(peer_lb.status_code, 200)
        self.assertEqual(peer_lb.data[0]['username'], 'Peserta Anonim #1')
        self.assertIsNone(peer_lb.data[0]['participant_id'])

        # Student 1 themselves still sees their own username
        self.client.force_authenticate(user=self.org_a_student_1)
        self_lb = self.client.get(f'/api/exams/{self.exam_a.id}/leaderboard/')
        self.assertEqual(self_lb.status_code, 200)
        self.assertEqual(self_lb.data[0]['username'], self.org_a_student_1.username)

        # Instant revocation when OrganizationMember.is_active -> False
        self.member_a_teacher.is_active = False
        self.member_a_teacher.save(update_fields=['is_active'])
        self.client.force_authenticate(user=self.org_a_teacher)
        self.assertEqual(
            self.client.get(f'/api/organizations/{self.org_a.id}/exams/').status_code,
            403,
        )
        self.assertEqual(
            self.client.get(f'/api/exams/{self.exam_a.id}/leaderboard/').status_code,
            404,
        )

        # Instant revocation when Organization.is_active -> False
        self.org_a.is_active = False
        self.org_a.save(update_fields=['is_active'])
        self.client.force_authenticate(user=self.org_a_admin)
        self.assertIn(
            self.client.get(f'/api/organizations/{self.org_a.id}/reports/overview/').status_code,
            {403, 404},
        )
        self.assertIn(
            self.client.get(f'/api/organizations/{self.org_a.id}/subscription/').status_code,
            {403, 404},
        )

    def test_b2b_hot_paths_have_constant_query_count(self):
        """Ensure monitor, grading-queue, overview & ranking stay O(1) queries as participants grow."""
        items = list(self.rev_a.items.prefetch_related('options').order_by('question_order'))
        correct_opt = next(o for o in items[0].options.all() if o.is_correct_snapshot)

        def _add_submitted_students(start_idx: int, count: int):
            for idx in range(start_idx, start_idx + count):
                u = User.objects.create_user(
                    username=f'scale_s_{idx}',
                    email=f'scale_s_{idx}@sec-a.sch.id',
                    password='StrongPassword123!',
                )
                mem, _ = add_or_update_member(
                    organization=self.org_a,
                    user=u,
                    role=OrganizationMember.Role.STUDENT,
                    branch=self.branch_a,
                    member_code=f'SC-{idx:03d}',
                    actor=self.org_a_admin,
                )
                assign_member_to_class_group(class_group=self.class_a, member=mem)
                att, _ = start_or_resume_attempt(
                    self.exam_a,
                    participant_id=u.id,
                    user=u,
                    session_id=self.session_a.id,
                )
                save_attempt_response(
                    att,
                    item_id=items[0].id,
                    selected_option_id=correct_opt.id,
                )
                save_attempt_response(
                    att,
                    item_id=items[1].id,
                    answer_text=f'Jawaban uraian peserta {idx}.',
                )
                submit_attempt(att)

        def _measure_hot_paths() -> dict[str, int]:
            self.client.force_authenticate(user=self.org_a_admin)
            endpoints = {
                'monitor': f'/api/organizations/{self.org_a.id}/sessions/{self.session_a.id}/monitor/',
                'grading_queue': f'/api/organizations/{self.org_a.id}/grading-queue/',
                'reports_overview': f'/api/organizations/{self.org_a.id}/reports/overview/',
                'reports_ranking': f'/api/organizations/{self.org_a.id}/reports/ranking/',
            }
            counts = {}
            for name, url in endpoints.items():
                with CaptureQueriesContext(connection) as ctx:
                    resp = self.client.get(url)
                self.assertEqual(resp.status_code, 200, f'{name} failed: {resp.data}')
                counts[name] = len(ctx.captured_queries)
            return counts

        # Cohort 1: 3 additional submitted students (total 4 submitted + 1 in_progress)
        _add_submitted_students(1, 3)
        counts_small = _measure_hot_paths()

        # Cohort 2: +9 more submitted students (total 13 submitted + 1 in_progress)
        _add_submitted_students(4, 9)
        counts_large = _measure_hot_paths()

        # Verify zero linear query growth (O(1) query complexity across all 4 B2B hot-paths)
        self.assertEqual(
            AttemptResponse.objects.filter(
                attempt__organization=self.org_a,
                item__question_type_snapshot='ESSAY',
            ).count(),
            13,
        )
        for name in counts_small:
            self.assertEqual(
                counts_large[name],
                counts_small[name],
                f'N+1 detected on {name}: small={counts_small[name]} queries vs large={counts_large[name]} queries',
            )
