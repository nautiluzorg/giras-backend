from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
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

from .models import Attempt
from .services import save_attempt_response, start_attempt, submit_attempt

User = get_user_model()


def _make_published_q(author, code, text, org):
    qv = create_manual_question(
        {
            'code': code,
            'question_text': text,
            'question_type': 'SINGLE_CHOICE',
            'difficulty': 'EASY',
            'options': [
                {'option_text': 'Benar', 'is_correct': True},
                {'option_text': 'Salah', 'is_correct': False},
            ],
        },
        author=author,
        organization=org,
        visibility=ContentVisibility.ORG_PRIVATE,
    )
    submit_version_for_review(qv, actor=author)
    review_question_version(qv, reviewer=author, decision='APPROVED')
    return publish_question_version(qv, actor=author)


class ProctorMonitorAndIncidentControlTests(TestCase):
    def setUp(self):
        ensure_default_roles()
        self.client = APIClient()

        self.plat_admin = User.objects.create_user(
            username='pr_plat_admin',
            email='pr_plat@giras.id',
            password='StrongPassword123!',
        )
        assign_role(self.plat_admin, ROLE_ADMIN)

        self.org_a_admin = User.objects.create_user(
            username='pr_admin_a',
            email='pr_admin_a@sman1.sch.id',
            password='StrongPassword123!',
        )
        self.proctor_a = User.objects.create_user(
            username='pr_proctor_a',
            email='proctor_a@sman1.sch.id',
            password='StrongPassword123!',
        )
        self.org_b_admin = User.objects.create_user(
            username='pr_admin_b',
            email='pr_admin_b@bimbel.id',
            password='StrongPassword123!',
        )
        self.student_1 = User.objects.create_user(
            username='pr_siswa_1',
            email='s1@sman1.sch.id',
            password='StrongPassword123!',
        )
        self.student_2 = User.objects.create_user(
            username='pr_siswa_2',
            email='s2@sman1.sch.id',
            password='StrongPassword123!',
        )
        self.student_3 = User.objects.create_user(
            username='pr_siswa_3',
            email='s3@sman1.sch.id',
            password='StrongPassword123!',
        )

        self.org_a = create_organization(
            code='ORG-PR-A',
            name='SMA Pengawas A',
            org_type=Organization.OrgType.SCHOOL,
            owner_user=self.org_a_admin,
            actor=self.plat_admin,
        )
        self.org_b = create_organization(
            code='ORG-PR-B',
            name='Bimbel Pengawas B',
            org_type=Organization.OrgType.BIMBEL,
            owner_user=self.org_b_admin,
            actor=self.plat_admin,
        )
        add_or_update_member(
            organization=self.org_a,
            user=self.proctor_a,
            role=OrganizationMember.Role.PROCTOR,
            actor=self.org_a_admin,
        )
        self.class_a = ClassGroup.objects.create(
            organization=self.org_a,
            code='XII-A',
            name='Kelas XII A',
            academic_year='2026/2027',
        )
        for idx, stu in enumerate((self.student_1, self.student_2, self.student_3), start=1):
            mem, _ = add_or_update_member(
                organization=self.org_a,
                user=stu,
                role=OrganizationMember.Role.STUDENT,
                member_code=f'NIS-PR-0{idx}',
                actor=self.org_a_admin,
            )
            assign_member_to_class_group(class_group=self.class_a, member=mem)

        q1 = _make_published_q(self.org_a_admin, 'PR-Q1', 'Soal 1', self.org_a)
        q2 = _make_published_q(self.org_a_admin, 'PR-Q2', 'Soal 2', self.org_a)
        self.exam = Exam.objects.create(
            title='STS Fisika XII',
            duration=60,
            organization=self.org_a,
            visibility=ExamVisibility.ORG_ONLY,
            assessment_status=AssessmentStatus.INSTITUTIONAL_INTERNAL,
        )
        rev = create_draft_revision(self.exam, created_by=self.org_a_admin)
        self.rev = publish_assessment_revision(
            rev,
            item_specs=[
                {'question_version_id': q1.id, 'weight': '1'},
                {'question_version_id': q2.id, 'weight': '1'},
            ],
        )
        self.session = ExamSession.objects.create(
            exam=self.exam,
            organization=self.org_a,
            code='STS-FIS-1',
            title='Gelombang 1 Fisika',
            session_status=ExamSession.SessionStatus.OPEN,
            created_by=self.org_a_admin,
        )
        self.session.target_class_groups.add(self.class_a)

        # Student 1: IN_PROGRESS with 1/2 answered and stale last_activity_at
        self.att_1 = start_attempt(
            self.exam,
            participant_id=self.student_1.id,
            user=self.student_1,
            session_id=self.session.id,
        )
        first_item = self.rev.items.order_by('question_order').first()
        first_opt = first_item.options.filter(is_correct_snapshot=True).first()
        save_attempt_response(
            self.att_1,
            item_id=first_item.id,
            selected_option_id=first_opt.id,
        )
        Attempt.objects.filter(pk=self.att_1.pk).update(
            last_activity_at=timezone.now() - timedelta(minutes=5)
        )

        # Student 2: SUBMITTED
        self.att_2 = start_attempt(
            self.exam,
            participant_id=self.student_2.id,
            user=self.student_2,
            session_id=self.session.id,
        )
        save_attempt_response(
            self.att_2,
            item_id=first_item.id,
            selected_option_id=first_opt.id,
        )
        submit_attempt(self.att_2)

        # Student 3: NOT_STARTED

    def test_proctor_session_monitor_and_heartbeat_clears_stalled_flag(self):
        self.client.force_authenticate(user=self.proctor_a)
        resp = self.client.get(
            f'/api/organizations/{self.org_a.id}/sessions/{self.session.id}/monitor/'
        )
        self.assertEqual(resp.status_code, 200)
        summary = resp.data['summary']
        self.assertEqual(summary['total_eligible'], 3)
        self.assertEqual(summary['in_progress_count'], 1)
        self.assertEqual(summary['submitted_count'], 1)
        self.assertEqual(summary['not_started_count'], 1)
        self.assertEqual(summary['stalled_count'], 1)

        by_user = {row['participant_id']: row for row in resp.data['participants']}
        self.assertTrue(by_user[self.student_1.id]['is_stalled'])
        self.assertEqual(by_user[self.student_1.id]['answered_count'], 1)
        self.assertEqual(by_user[self.student_1.id]['total_questions'], 2)
        self.assertEqual(by_user[self.student_1.id]['progress_percent'], 50.0)
        self.assertEqual(by_user[self.student_3.id]['monitor_status'], 'NOT_STARTED')

        # Student 1 sends heartbeat -> is_stalled becomes False
        self.client.force_authenticate(user=self.student_1)
        hb = self.client.post(f'/api/attempts/{self.att_1.id}/heartbeat/')
        self.assertEqual(hb.status_code, 200)
        self.assertIsNotNone(hb.data['last_activity_at'])

        self.client.force_authenticate(user=self.proctor_a)
        resp_after = self.client.get(
            f'/api/organizations/{self.org_a.id}/sessions/{self.session.id}/monitor/'
        )
        self.assertEqual(resp_after.data['summary']['stalled_count'], 0)

    def test_proctor_extend_time_reopen_expired_and_force_submit_with_audit_logs(self):
        self.client.force_authenticate(user=self.proctor_a)
        old_expiry = self.att_1.expires_at

        ext = self.client.post(
            f'/api/organizations/{self.org_a.id}/attempts/{self.att_1.id}/extend-time/',
            {'minutes': 15, 'reason': 'Gangguan WiFi ruang lab 2'},
            format='json',
        )
        self.assertEqual(ext.status_code, 200)
        self.assertEqual(ext.data['extra_time_minutes'], 15)
        self.att_1.refresh_from_db()
        self.assertEqual(self.att_1.expires_at, old_expiry + timedelta(minutes=15))
        self.assertTrue(
            AuditLog.objects.filter(
                action=AuditLog.Action.ATTEMPT_TIME_EXTENDED,
                target_type='Attempt',
                target_id=str(self.att_1.id),
            ).exists()
        )

        # Submitted attempt cannot be extended
        ext_sub = self.client.post(
            f'/api/organizations/{self.org_a.id}/attempts/{self.att_2.id}/extend-time/',
            {'minutes': 10, 'reason': 'Percobaan invalid'},
            format='json',
        )
        self.assertEqual(ext_sub.status_code, 409)

        # Force submit Student 1
        fs = self.client.post(
            f'/api/organizations/{self.org_a.id}/attempts/{self.att_1.id}/force-submit/',
            {'reason': 'Waktu sesi ruangan berakhir oleh pengawas'},
            format='json',
        )
        self.assertEqual(fs.status_code, 200)
        self.assertEqual(fs.data['attempt']['status'], Attempt.Status.SUBMITTED)
        self.assertEqual(fs.data['score']['percentage'], '50.000')
        self.assertTrue(
            AuditLog.objects.filter(
                action=AuditLog.Action.ATTEMPT_FORCE_SUBMITTED,
                target_type='Attempt',
                target_id=str(self.att_1.id),
            ).exists()
        )

        # Reopening an EXPIRED attempt works when allow_reopen_expired=True
        att_3 = start_attempt(
            self.exam,
            participant_id=self.student_3.id,
            user=self.student_3,
            session_id=self.session.id,
        )
        Attempt.objects.filter(pk=att_3.pk).update(
            status=Attempt.Status.EXPIRED,
            finished_at=timezone.now(),
        )
        reopen = self.client.post(
            f'/api/organizations/{self.org_a.id}/attempts/{att_3.id}/extend-time/',
            {
                'minutes': 10,
                'reason': 'Kompensasi mati listrik mendadak',
                'allow_reopen_expired': True,
            },
            format='json',
        )
        self.assertEqual(reopen.status_code, 200)
        self.assertEqual(reopen.data['status'], Attempt.Status.IN_PROGRESS)
        self.assertEqual(reopen.data['extra_time_minutes'], 10)

    def test_cross_tenant_and_student_forbidden_from_proctor_endpoints(self):
        # Org B admin cannot monitor or control Org A session/attempts
        self.client.force_authenticate(user=self.org_b_admin)
        self.assertEqual(
            self.client.get(
                f'/api/organizations/{self.org_a.id}/sessions/{self.session.id}/monitor/'
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(
                f'/api/organizations/{self.org_b.id}/sessions/{self.session.id}/monitor/'
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                f'/api/organizations/{self.org_b.id}/attempts/{self.att_1.id}/extend-time/',
                {'minutes': 10, 'reason': 'Cross tenant hack'},
                format='json',
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                f'/api/organizations/{self.org_b.id}/attempts/{self.att_1.id}/force-submit/',
                {'reason': 'Cross tenant hack'},
                format='json',
            ).status_code,
            404,
        )

        # Student cannot access proctor endpoints
        self.client.force_authenticate(user=self.student_1)
        self.assertEqual(
            self.client.get(
                f'/api/organizations/{self.org_a.id}/sessions/{self.session.id}/monitor/'
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                f'/api/organizations/{self.org_a.id}/attempts/{self.att_1.id}/extend-time/',
                {'minutes': 10, 'reason': 'Self extend hack'},
                format='json',
            ).status_code,
            403,
        )
