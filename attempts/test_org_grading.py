from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from accounts.models import AuditLog
from config.permissions import ROLE_ADMIN, assign_role, ensure_default_roles
from exams.models import AssessmentStatus, Exam, ExamSession, ExamVisibility
from exams.services import create_draft_revision, publish_assessment_revision
from organizations.models import ClassGroup, Organization, OrganizationMember
from organizations.services import (
    add_or_update_member,
    assign_member_to_class_group,
    create_organization,
)
from questions.models import ContentVisibility
from questions.services.authoring import create_manual_question
from questions.services.review import (
    publish_question_version,
    review_question_version,
    submit_version_for_review,
)

from .services import save_attempt_response, start_attempt, submit_attempt

User = get_user_model()


class OrgEssayGradingQueueTests(TestCase):
    def setUp(self):
        ensure_default_roles()
        self.client = APIClient()

        self.plat_admin = User.objects.create_user(
            username='gr_plat_admin',
            email='gr_plat@giras.id',
            password='StrongPassword123!',
        )
        assign_role(self.plat_admin, ROLE_ADMIN)

        self.org_a_admin = User.objects.create_user(
            username='gr_admin_a',
            email='gr_admin_a@sman1.sch.id',
            password='StrongPassword123!',
        )
        self.teacher_a = User.objects.create_user(
            username='gr_teacher_a',
            email='gr_teacher_a@sman1.sch.id',
            password='StrongPassword123!',
        )
        self.proctor_a = User.objects.create_user(
            username='gr_proctor_a',
            email='gr_proctor_a@sman1.sch.id',
            password='StrongPassword123!',
        )
        self.student_1 = User.objects.create_user(
            username='gr_siswa_1',
            email='gr_s1@sman1.sch.id',
            password='StrongPassword123!',
        )
        self.student_2 = User.objects.create_user(
            username='gr_siswa_2',
            email='gr_s2@sman1.sch.id',
            password='StrongPassword123!',
        )
        self.org_b_admin = User.objects.create_user(
            username='gr_admin_b',
            email='gr_admin_b@bimbel.id',
            password='StrongPassword123!',
        )

        self.org_a = create_organization(
            code='ORG-GR-A',
            name='SMA Grading A',
            org_type=Organization.OrgType.SCHOOL,
            owner_user=self.org_a_admin,
            actor=self.plat_admin,
        )
        self.org_b = create_organization(
            code='ORG-GR-B',
            name='Bimbel Grading B',
            org_type=Organization.OrgType.BIMBEL,
            owner_user=self.org_b_admin,
            actor=self.plat_admin,
        )
        add_or_update_member(
            organization=self.org_a,
            user=self.teacher_a,
            role=OrganizationMember.Role.TEACHER,
            actor=self.org_a_admin,
        )
        add_or_update_member(
            organization=self.org_a,
            user=self.proctor_a,
            role=OrganizationMember.Role.PROCTOR,
            actor=self.org_a_admin,
        )
        self.class_a = ClassGroup.objects.create(
            organization=self.org_a,
            code='XII-GR-1',
            name='XII Grading 1',
            academic_year='2026/2027',
        )
        for stu in (self.student_1, self.student_2):
            mem, _ = add_or_update_member(
                organization=self.org_a,
                user=stu,
                role=OrganizationMember.Role.STUDENT,
                actor=self.org_a_admin,
            )
            assign_member_to_class_group(class_group=self.class_a, member=mem)

        # 1 objective question (weight 5) + 1 ESSAY question (weight 10)
        q_mc = create_manual_question(
            {
                'code': 'GR-MC-1',
                'question_text': '1 + 1 = ?',
                'question_type': 'SINGLE_CHOICE',
                'difficulty': 'EASY',
                'options': [
                    {'option_text': '2', 'is_correct': True},
                    {'option_text': '3', 'is_correct': False},
                ],
            },
            author=self.teacher_a,
            organization=self.org_a,
            visibility=ContentVisibility.ORG_PRIVATE,
        )
        submit_version_for_review(q_mc, actor=self.teacher_a)
        review_question_version(q_mc, reviewer=self.org_a_admin, decision='APPROVED')
        q_mc = publish_question_version(q_mc, actor=self.org_a_admin)

        q_essay = create_manual_question(
            {
                'code': 'GR-ESSAY-1',
                'question_text': 'Jelaskan hukum Newton II secara singkat.',
                'question_type': 'ESSAY',
                'difficulty': 'MEDIUM',
                'expected_answer_text': 'Percepatan berbanding lurus dengan gaya (F = m * a).',
            },
            author=self.teacher_a,
            organization=self.org_a,
            visibility=ContentVisibility.ORG_PRIVATE,
        )
        submit_version_for_review(q_essay, actor=self.teacher_a)
        review_question_version(q_essay, reviewer=self.org_a_admin, decision='APPROVED')
        q_essay = publish_question_version(q_essay, actor=self.org_a_admin)

        self.exam = Exam.objects.create(
            title='SAS Fisika Uraian',
            duration=60,
            organization=self.org_a,
            visibility=ExamVisibility.ORG_ONLY,
            assessment_status=AssessmentStatus.INSTITUTIONAL_INTERNAL,
        )
        rev = create_draft_revision(self.exam, created_by=self.teacher_a)
        self.rev = publish_assessment_revision(
            rev,
            item_specs=[
                {'question_version_id': q_mc.id, 'weight': '5'},
                {'question_version_id': q_essay.id, 'weight': '10'},
            ],
        )
        self.session = ExamSession.objects.create(
            exam=self.exam,
            organization=self.org_a,
            code='GR-SESS-1',
            title='Sesi Uraian 1',
            session_status=ExamSession.SessionStatus.OPEN,
            created_by=self.teacher_a,
        )
        self.session.target_class_groups.add(self.class_a)

        items = list(self.rev.items.order_by('question_order'))
        self.mc_item, self.essay_item = items[0], items[1]
        mc_correct = self.mc_item.options.filter(is_correct_snapshot=True).first()

        # Student 1 finishes exam (MC correct + Essay answered)
        self.att_1 = start_attempt(
            self.exam,
            participant_id=self.student_1.id,
            user=self.student_1,
            session_id=self.session.id,
        )
        save_attempt_response(self.att_1, item_id=self.mc_item.id, selected_option_id=mc_correct.id)
        self.essay_resp_1 = save_attempt_response(
            self.att_1,
            item_id=self.essay_item.id,
            answer_text='F = m x a, gaya sebanding dengan massa dan percepatan.',
        )
        submit_attempt(self.att_1)

        # Student 2 still IN_PROGRESS (must not appear in grading queue & cannot be graded yet)
        self.att_2 = start_attempt(
            self.exam,
            participant_id=self.student_2.id,
            user=self.student_2,
            session_id=self.session.id,
        )
        self.essay_resp_2 = save_attempt_response(
            self.att_2,
            item_id=self.essay_item.id,
            answer_text='Masih mengetik...',
        )

    def test_teacher_views_session_grading_queue_and_grades_essay_with_audit_log(self):
        self.client.force_authenticate(user=self.teacher_a)

        q_resp = self.client.get(
            f'/api/organizations/{self.org_a.id}/sessions/{self.session.id}/grading-queue/'
        )
        self.assertEqual(q_resp.status_code, 200)
        self.assertEqual(q_resp.data['summary']['pending_count'], 1)
        self.assertEqual(q_resp.data['summary']['graded_count'], 0)
        self.assertEqual(len(q_resp.data['results']), 1)
        self.assertEqual(q_resp.data['results'][0]['id'], self.essay_resp_1.id)
        self.assertEqual(q_resp.data['results'][0]['max_weight'], '10.000')

        # Score exceeding weight -> 400
        too_high = self.client.post(
            f'/api/organizations/{self.org_a.id}/attempts/{self.att_1.id}/responses/{self.essay_resp_1.id}/grade/',
            {'score': '12.000', 'grading_notes': 'Terlalu tinggi'},
            format='json',
        )
        self.assertEqual(too_high.status_code, 400)

        # Grading IN_PROGRESS attempt -> 409
        in_prog = self.client.post(
            f'/api/organizations/{self.org_a.id}/attempts/{self.att_2.id}/responses/{self.essay_resp_2.id}/grade/',
            {'score': '5.000', 'grading_notes': 'Belum selesai'},
            format='json',
        )
        self.assertEqual(in_prog.status_code, 409)

        # Valid partial grade: 7.5 / 10 -> total score becomes 5 + 7.5 = 12.5 / 15
        grade_ok = self.client.post(
            f'/api/organizations/{self.org_a.id}/attempts/{self.att_1.id}/responses/{self.essay_resp_1.id}/grade/',
            {'score': '7.500', 'grading_notes': 'Konsep tepat, kurang contoh aplikasi.'},
            format='json',
        )
        self.assertEqual(grade_ok.status_code, 200)
        self.assertEqual(grade_ok.data['response']['score'], '7.500')
        self.assertEqual(grade_ok.data['score']['total_score'], '12.500')
        self.assertEqual(grade_ok.data['score']['max_score'], '15.000')

        # Queue pending_count now 0, graded_count 1
        after_q = self.client.get(
            f'/api/organizations/{self.org_a.id}/grading-queue/?graded_filter=GRADED'
        )
        self.assertEqual(after_q.status_code, 200)
        self.assertEqual(after_q.data['summary']['pending_count'], 0)
        self.assertEqual(after_q.data['summary']['graded_count'], 1)
        self.assertEqual(after_q.data['results'][0]['graded_by_username'], self.teacher_a.username)

        # AuditLog recorded for teacher
        self.assertTrue(
            AuditLog.objects.filter(
                action=AuditLog.Action.GRADE_UPDATED,
                actor=self.teacher_a,
                target_type='AttemptResponse',
                target_id=str(self.essay_resp_1.id),
            ).exists()
        )

    def test_cross_tenant_proctor_and_student_cannot_access_grading_queue_or_grade(self):
        # Org B admin blocked
        self.client.force_authenticate(user=self.org_b_admin)
        self.assertEqual(
            self.client.get(f'/api/organizations/{self.org_a.id}/grading-queue/').status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                f'/api/organizations/{self.org_b.id}/attempts/{self.att_1.id}/responses/{self.essay_resp_1.id}/grade/',
                {'score': '10.000'},
                format='json',
            ).status_code,
            404,
        )

        # Proctor & Student in Org A blocked (only ORG_ADMIN & TEACHER can grade)
        for user in (self.proctor_a, self.student_1):
            self.client.force_authenticate(user=user)
            self.assertEqual(
                self.client.get(f'/api/organizations/{self.org_a.id}/grading-queue/').status_code,
                403,
            )
            self.assertEqual(
                self.client.post(
                    f'/api/organizations/{self.org_a.id}/attempts/{self.att_1.id}/responses/{self.essay_resp_1.id}/grade/',
                    {'score': '10.000'},
                    format='json',
                ).status_code,
                403,
            )
