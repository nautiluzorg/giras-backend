from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from attempts.models import Attempt
from config.permissions import ROLE_ADMIN, ROLE_PARTICIPANT, assign_role, ensure_default_roles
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

from .models import AssessmentStatus, ExamSession, ExamVisibility

User = get_user_model()


def _create_published_question(author, code, text, *, organization=None, visibility=None):
    qv = create_manual_question(
        {
            'code': code,
            'question_text': text,
            'question_type': 'SINGLE_CHOICE',
            'difficulty': 'MEDIUM',
            'options': [
                {'option_text': 'Benar', 'is_correct': True},
                {'option_text': 'Salah', 'is_correct': False},
            ],
        },
        author=author,
        organization=organization,
        visibility=visibility,
    )
    submit_version_for_review(qv, actor=author)
    review_question_version(qv, reviewer=author, decision='APPROVED')
    return publish_question_version(qv, actor=author)


class InstitutionalExamAndSessionTests(TestCase):
    def setUp(self):
        ensure_default_roles()
        self.client = APIClient()

        self.plat_admin = User.objects.create_user(
            username='ex_plat_admin',
            email='ex_plat@giras.id',
            password='StrongPassword123!',
        )
        assign_role(self.plat_admin, ROLE_ADMIN)

        self.org_a_admin = User.objects.create_user(
            username='ex_admin_a',
            email='ex_admin_a@sman1.sch.id',
            password='StrongPassword123!',
        )
        self.org_a_teacher = User.objects.create_user(
            username='ex_guru_a',
            email='ex_guru_a@sman1.sch.id',
            password='StrongPassword123!',
        )
        self.student_ipa = User.objects.create_user(
            username='ex_siswa_ipa',
            email='ipa@sman1.sch.id',
            password='StrongPassword123!',
        )
        self.student_ips = User.objects.create_user(
            username='ex_siswa_ips',
            email='ips@sman1.sch.id',
            password='StrongPassword123!',
        )
        self.outsider = User.objects.create_user(
            username='ex_outsider',
            email='outsider@example.com',
            password='StrongPassword123!',
        )
        assign_role(self.outsider, ROLE_PARTICIPANT)

        self.org_b_admin = User.objects.create_user(
            username='ex_admin_b',
            email='ex_admin_b@bimbel.id',
            password='StrongPassword123!',
        )

        self.org_a = create_organization(
            code='SMAN1-EX',
            name='SMAN 1 Exam Test',
            org_type=Organization.OrgType.SCHOOL,
            owner_user=self.org_a_admin,
            actor=self.plat_admin,
        )
        self.org_b = create_organization(
            code='BIMBEL-EX',
            name='Bimbel Exam Test',
            org_type=Organization.OrgType.BIMBEL,
            owner_user=self.org_b_admin,
            actor=self.plat_admin,
        )

        add_or_update_member(
            organization=self.org_a,
            user=self.org_a_teacher,
            role=OrganizationMember.Role.TEACHER,
            actor=self.org_a_admin,
        )
        self.mem_ipa, _ = add_or_update_member(
            organization=self.org_a,
            user=self.student_ipa,
            role=OrganizationMember.Role.STUDENT,
            actor=self.org_a_admin,
        )
        self.mem_ips, _ = add_or_update_member(
            organization=self.org_a,
            user=self.student_ips,
            role=OrganizationMember.Role.STUDENT,
            actor=self.org_a_admin,
        )

        self.class_ipa = ClassGroup.objects.create(
            organization=self.org_a,
            code='XII-IPA-1',
            name='XII IPA 1',
            academic_year='2026/2027',
        )
        self.class_ips = ClassGroup.objects.create(
            organization=self.org_a,
            code='XII-IPS-1',
            name='XII IPS 1',
            academic_year='2026/2027',
        )
        assign_member_to_class_group(class_group=self.class_ipa, member=self.mem_ipa)
        assign_member_to_class_group(class_group=self.class_ips, member=self.mem_ips)

        self.q_global = _create_published_question(
            self.plat_admin,
            'EX-GLB-1',
            'Soal global platform',
        )
        self.q_org_a = _create_published_question(
            self.org_a_teacher,
            'EX-ORGA-1',
            'Soal internal SMA A',
            organization=self.org_a,
            visibility=ContentVisibility.ORG_PRIVATE,
        )
        self.q_org_b = _create_published_question(
            self.org_b_admin,
            'EX-ORGB-1',
            'Soal privat Bimbel B',
            organization=self.org_b,
            visibility=ContentVisibility.ORG_PRIVATE,
        )

    def _create_and_publish_org_a_exam(self):
        self.client.force_authenticate(user=self.org_a_teacher)
        exam_resp = self.client.post(
            f'/api/organizations/{self.org_a.id}/exams/',
            {'title': 'SAS Matematika XII', 'duration': 60},
            format='json',
        )
        self.assertEqual(exam_resp.status_code, 201)
        self.assertEqual(exam_resp.data['visibility'], ExamVisibility.ORG_ONLY)
        self.assertEqual(exam_resp.data['assessment_status'], AssessmentStatus.INSTITUTIONAL_INTERNAL)
        exam_id = exam_resp.data['id']

        rev_resp = self.client.post(
            f'/api/organizations/{self.org_a.id}/exams/{exam_id}/revisions/',
            {},
            format='json',
        )
        self.assertEqual(rev_resp.status_code, 201)
        rev_id = rev_resp.data['id']

        # Attempt to publish with Org B's private question MUST be rejected
        bad_pub = self.client.post(
            f'/api/organizations/{self.org_a.id}/exams/revisions/{rev_id}/publish/',
            {'items': [{'question_version_id': self.q_org_b.id, 'weight': '1'}]},
            format='json',
        )
        self.assertEqual(bad_pub.status_code, 400)

        # Publish with Org A private question + PLATFORM_PUBLIC question succeeds
        pub_resp = self.client.post(
            f'/api/organizations/{self.org_a.id}/exams/revisions/{rev_id}/publish/',
            {
                'items': [
                    {'question_version_id': self.q_org_a.id, 'weight': '1'},
                    {'question_version_id': self.q_global.id, 'weight': '1'},
                ],
            },
            format='json',
        )
        self.assertEqual(pub_resp.status_code, 200)
        self.assertEqual(pub_resp.data['status'], 'PUBLISHED')
        return exam_id

    def test_org_only_exam_hidden_from_outsiders_and_blocks_non_members(self):
        exam_id = self._create_and_publish_org_a_exam()

        # Outsider does not see ORG_ONLY exam in /api/exams/ and cannot start it
        self.client.force_authenticate(user=self.outsider)
        list_resp = self.client.get('/api/exams/')
        self.assertEqual(list_resp.status_code, 200)
        self.assertNotIn(exam_id, {e['id'] for e in list_resp.data})
        self.assertEqual(self.client.get(f'/api/exams/{exam_id}/').status_code, 404)

        start_forbidden = self.client.post(
            f'/api/attempts/exams/{exam_id}/start/',
            {},
            format='json',
        )
        self.assertEqual(start_forbidden.status_code, 403)

    def test_class_targeted_session_and_makeup_remedial_eligibility_and_late_join(self):
        exam_id = self._create_and_publish_org_a_exam()
        now = timezone.now()

        self.client.force_authenticate(user=self.org_a_teacher)
        # 1. REGULAR session for XII-IPA-1 only, with token
        reg_resp = self.client.post(
            f'/api/organizations/{self.org_a.id}/exams/{exam_id}/sessions/',
            {
                'code': 'SAS-IPA-1',
                'title': 'SAS Matematika XII IPA 1',
                'session_type': ExamSession.SessionType.REGULAR,
                'session_status': ExamSession.SessionStatus.OPEN,
                'access_token': 'IPA2026',
                'starts_at': (now - timedelta(minutes=5)).isoformat(),
                'ends_at': (now + timedelta(hours=2)).isoformat(),
                'target_class_groups': [self.class_ipa.id],
            },
            format='json',
        )
        self.assertEqual(reg_resp.status_code, 201)
        reg_session_id = reg_resp.data['id']

        # 2. MAKEUP (Susulan) session exclusively for student_ips
        makeup_resp = self.client.post(
            f'/api/organizations/{self.org_a.id}/exams/{exam_id}/sessions/',
            {
                'code': 'SAS-SUSULAN-1',
                'title': 'Susulan SAS Matematika',
                'session_type': ExamSession.SessionType.MAKEUP,
                'session_status': ExamSession.SessionStatus.OPEN,
                'starts_at': (now - timedelta(minutes=5)).isoformat(),
                'ends_at': (now + timedelta(hours=2)).isoformat(),
                'eligible_users': [self.student_ips.id],
            },
            format='json',
        )
        self.assertEqual(makeup_resp.status_code, 201)
        makeup_session_id = makeup_resp.data['id']

        # 3. Late-join restricted session (started 30m ago, max late 15m)
        late_resp = self.client.post(
            f'/api/organizations/{self.org_a.id}/exams/{exam_id}/sessions/',
            {
                'code': 'SAS-LATE-TEST',
                'title': 'Sesi Ketat Waktu',
                'session_type': ExamSession.SessionType.REMEDIAL,
                'session_status': ExamSession.SessionStatus.OPEN,
                'starts_at': (now - timedelta(minutes=30)).isoformat(),
                'ends_at': (now + timedelta(hours=1)).isoformat(),
                'allow_late_join_minutes': 15,
                'eligible_users': [self.student_ips.id],
            },
            format='json',
        )
        self.assertEqual(late_resp.status_code, 201)
        late_session_id = late_resp.data['id']

        # Student IPS cannot see IPA regular session in my-sessions, and gets 403 starting it
        self.client.force_authenticate(user=self.student_ips)
        ips_sessions = self.client.get(f'/api/organizations/{self.org_a.id}/my-sessions/')
        ips_session_ids = {s['id'] for s in ips_sessions.data['results']}
        self.assertNotIn(reg_session_id, ips_session_ids)
        self.assertIn(makeup_session_id, ips_session_ids)

        self.assertEqual(
            self.client.post(
                f'/api/attempts/exams/{exam_id}/start/',
                {'session_id': reg_session_id, 'access_token': 'IPA2026'},
                format='json',
            ).status_code,
            403,
        )

        # Student IPS blocked by late-join deadline on late_session
        self.assertEqual(
            self.client.post(
                f'/api/attempts/exams/{exam_id}/start/',
                {'session_id': late_session_id},
                format='json',
            ).status_code,
            409,
        )

        # Student IPS succeeds on MAKEUP session; organization & class_group auto-populated
        makeup_start = self.client.post(
            f'/api/attempts/exams/{exam_id}/start/',
            {'session_id': makeup_session_id},
            format='json',
        )
        self.assertEqual(makeup_start.status_code, 201)
        self.assertEqual(makeup_start.data['organization'], self.org_a.id)
        self.assertEqual(makeup_start.data['class_group'], self.class_ips.id)

        # Student IPA blocked on IPS MAKEUP session, succeeds on IPA REGULAR session
        self.client.force_authenticate(user=self.student_ipa)
        self.assertEqual(
            self.client.post(
                f'/api/attempts/exams/{exam_id}/start/',
                {'session_id': makeup_session_id},
                format='json',
            ).status_code,
            403,
        )
        ipa_start = self.client.post(
            f'/api/attempts/exams/{exam_id}/start/',
            {'session_id': reg_session_id, 'access_token': 'IPA2026'},
            format='json',
        )
        self.assertEqual(ipa_start.status_code, 201)
        attempt_ipa = Attempt.objects.get(pk=ipa_start.data['id'])
        self.assertEqual(attempt_ipa.organization_id, self.org_a.id)
        self.assertEqual(attempt_ipa.class_group_id, self.class_ipa.id)
