from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from accounts.services import get_or_create_profile
from config.permissions import ROLE_ADMIN, assign_role, ensure_default_roles
from exams.models import AssessmentStatus, Exam, ExamSession, ExamVisibility
from exams.services import create_draft_revision, publish_assessment_revision
from organizations.models import (
    ClassGroup,
    Organization,
    OrganizationBranch,
    OrganizationMember,
)
from organizations.services import (
    add_or_update_member,
    assign_member_to_class_group,
    create_organization,
)
from questions.models import ContentVisibility, Subject, Topic
from questions.services.authoring import create_manual_question
from questions.services.review import (
    publish_question_version,
    review_question_version,
    submit_version_for_review,
)

from .services import save_attempt_response, start_attempt, submit_attempt

User = get_user_model()


class OrgAcademicReportsAndRankingTests(TestCase):
    def setUp(self):
        ensure_default_roles()
        self.client = APIClient()

        self.plat_admin = User.objects.create_user(
            username='rp_plat_admin',
            email='rp_plat@giras.id',
            password='StrongPassword123!',
        )
        assign_role(self.plat_admin, ROLE_ADMIN)

        self.org_a_admin = User.objects.create_user(
            username='rp_admin_a',
            email='rp_admin_a@bimbel.id',
            password='StrongPassword123!',
        )
        self.principal_a = User.objects.create_user(
            username='rp_principal_a',
            email='rp_principal_a@bimbel.id',
            password='StrongPassword123!',
        )
        self.org_b_admin = User.objects.create_user(
            username='rp_admin_b',
            email='rp_admin_b@other.id',
            password='StrongPassword123!',
        )
        self.student_1 = User.objects.create_user(
            username='rp_siswa_1',
            email='rp_s1@bimbel.id',
            password='StrongPassword123!',
        )
        self.student_2 = User.objects.create_user(
            username='rp_siswa_2',
            email='rp_s2@bimbel.id',
            password='StrongPassword123!',
        )

        # Student 1 opts out of public peer ranking & has a formula-like name to test CSV sanitization
        prof_1 = get_or_create_profile(self.student_1)
        prof_1.full_name = '=Andi Juara'
        prof_1.allow_public_ranking = False
        prof_1.save()

        prof_2 = get_or_create_profile(self.student_2)
        prof_2.full_name = 'Budi Santoso'
        prof_2.allow_public_ranking = True
        prof_2.save()

        self.org_a = create_organization(
            code='ORG-RP-A',
            name='Bimbel Prestasi A',
            org_type=Organization.OrgType.BIMBEL,
            owner_user=self.org_a_admin,
            actor=self.plat_admin,
        )
        self.org_b = create_organization(
            code='ORG-RP-B',
            name='Sekolah Lain B',
            org_type=Organization.OrgType.SCHOOL,
            owner_user=self.org_b_admin,
            actor=self.plat_admin,
        )
        add_or_update_member(
            organization=self.org_a,
            user=self.principal_a,
            role=OrganizationMember.Role.PRINCIPAL,
            actor=self.org_a_admin,
        )

        self.branch_utara = OrganizationBranch.objects.create(
            organization=self.org_a,
            code='UTARA',
            name='Cabang Utara',
        )
        self.branch_selatan = OrganizationBranch.objects.create(
            organization=self.org_a,
            code='SELATAN',
            name='Cabang Selatan',
        )
        self.class_utara = ClassGroup.objects.create(
            organization=self.org_a,
            branch=self.branch_utara,
            code='BATCH-U1',
            name='Batch Utara 1',
            academic_year='2026/2027',
        )
        self.class_selatan = ClassGroup.objects.create(
            organization=self.org_a,
            branch=self.branch_selatan,
            code='BATCH-S1',
            name='Batch Selatan 1',
            academic_year='2026/2027',
        )

        mem_1, _ = add_or_update_member(
            organization=self.org_a,
            user=self.student_1,
            role=OrganizationMember.Role.STUDENT,
            branch=self.branch_utara,
            member_code='BMB-001',
            actor=self.org_a_admin,
        )
        mem_2, _ = add_or_update_member(
            organization=self.org_a,
            user=self.student_2,
            role=OrganizationMember.Role.STUDENT,
            branch=self.branch_selatan,
            member_code='BMB-002',
            actor=self.org_a_admin,
        )
        assign_member_to_class_group(class_group=self.class_utara, member=mem_1)
        assign_member_to_class_group(class_group=self.class_selatan, member=mem_2)

        subj = Subject.objects.create(code='RP-MAT', name='Matematika')
        topic_alg = Topic.objects.create(subject=subj, code='RP-ALG', name='Aljabar')
        topic_geo = Topic.objects.create(subject=subj, code='RP-GEO', name='Geometri')

        def make_q(code, text, topic):
            qv = create_manual_question(
                {
                    'code': code,
                    'question_text': text,
                    'question_type': 'SINGLE_CHOICE',
                    'difficulty': 'MEDIUM',
                    'subject_id': subj.id,
                    'topic_id': topic.id,
                    'options': [
                        {'option_text': 'Benar', 'is_correct': True},
                        {'option_text': 'Salah', 'is_correct': False},
                    ],
                },
                author=self.org_a_admin,
                organization=self.org_a,
                visibility=ContentVisibility.ORG_PRIVATE,
            )
            submit_version_for_review(qv, actor=self.org_a_admin)
            review_question_version(qv, reviewer=self.org_a_admin, decision='APPROVED')
            return publish_question_version(qv, actor=self.org_a_admin)

        q1 = make_q('RP-Q1', 'Soal Aljabar', topic_alg)
        q2 = make_q('RP-Q2', 'Soal Geometri', topic_geo)

        self.exam = Exam.objects.create(
            title='Tryout Bulanan Bimbel',
            duration=60,
            passing_score='75.000',
            organization=self.org_a,
            visibility=ExamVisibility.ORG_ONLY,
            assessment_status=AssessmentStatus.INSTITUTIONAL_INTERNAL,
        )
        rev = create_draft_revision(self.exam, created_by=self.org_a_admin)
        self.rev = publish_assessment_revision(
            rev,
            item_specs=[
                {'question_version_id': q1.id, 'weight': '50'},
                {'question_version_id': q2.id, 'weight': '50'},
            ],
        )
        self.session = ExamSession.objects.create(
            exam=self.exam,
            organization=self.org_a,
            code='TO-BULAN-1',
            title='Tryout Bulan 1',
            session_status=ExamSession.SessionStatus.OPEN,
            created_by=self.org_a_admin,
        )
        self.session.target_class_groups.add(self.class_utara, self.class_selatan)

        items = list(self.rev.items.order_by('question_order'))
        q1_ok = items[0].options.filter(is_correct_snapshot=True).first()
        q2_ok = items[1].options.filter(is_correct_snapshot=True).first()
        q2_wrong = items[1].options.filter(is_correct_snapshot=False).first()

        # Student 1 gets 100% (both right)
        att_1 = start_attempt(
            self.exam,
            participant_id=self.student_1.id,
            user=self.student_1,
            session_id=self.session.id,
        )
        save_attempt_response(att_1, item_id=items[0].id, selected_option_id=q1_ok.id)
        save_attempt_response(att_1, item_id=items[1].id, selected_option_id=q2_ok.id)
        submit_attempt(att_1)

        # Student 2 gets 50% (Aljabar right, Geometri wrong -> Geometri weakest topic)
        att_2 = start_attempt(
            self.exam,
            participant_id=self.student_2.id,
            user=self.student_2,
            session_id=self.session.id,
        )
        save_attempt_response(att_2, item_id=items[0].id, selected_option_id=q1_ok.id)
        save_attempt_response(att_2, item_id=items[1].id, selected_option_id=q2_wrong.id)
        submit_attempt(att_2)

    def test_principal_academic_overview_by_class_branch_and_topic_diagnostics(self):
        self.client.force_authenticate(user=self.principal_a)
        resp = self.client.get(f'/api/organizations/{self.org_a.id}/reports/overview/')
        self.assertEqual(resp.status_code, 200)

        overview = resp.data['overview']
        self.assertEqual(overview['participant_count'], 2)
        self.assertEqual(overview['avg_percentage'], 75.0)
        self.assertEqual(overview['pass_rate_percentage'], 50.0)

        self.assertEqual(len(resp.data['by_class_group']), 2)
        self.assertEqual(len(resp.data['by_branch']), 2)
        self.assertEqual(resp.data['by_branch'][0]['branch_name'], 'Cabang Utara')
        self.assertEqual(resp.data['by_branch'][0]['avg_percentage'], 100.0)

        # Geometri (50%) should appear first as weakest topic
        self.assertEqual(resp.data['weakest_topics'][0]['topic_name'], 'Geometri')
        self.assertEqual(resp.data['weakest_topics'][0]['percentage'], 50.0)

    def test_internal_ranking_respects_allow_public_ranking_consent_for_students(self):
        # Student 2 views ranking: Student 1 opted out -> anonymized
        self.client.force_authenticate(user=self.student_2)
        stu2_rank = self.client.get(f'/api/organizations/{self.org_a.id}/reports/ranking/')
        self.assertEqual(stu2_rank.status_code, 200)
        rows = stu2_rank.data['results']
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]['org_rank'], 1)
        self.assertTrue(rows[0]['is_anonymized'])
        self.assertEqual(rows[0]['full_name'], 'Peserta Anonim')
        self.assertIsNone(rows[0]['participant_id'])
        self.assertEqual(rows[1]['org_rank'], 2)
        self.assertFalse(rows[1]['is_anonymized'])
        self.assertEqual(rows[1]['full_name'], 'Budi Santoso')

        # Student 1 views ranking: sees own real identity
        self.client.force_authenticate(user=self.student_1)
        stu1_rank = self.client.get(f'/api/organizations/{self.org_a.id}/reports/ranking/')
        self.assertEqual(stu1_rank.data['results'][0]['full_name'], '=Andi Juara')
        self.assertFalse(stu1_rank.data['results'][0]['is_anonymized'])

        # Principal views ranking: sees full non-anonymized academic report
        self.client.force_authenticate(user=self.principal_a)
        staff_rank = self.client.get(f'/api/organizations/{self.org_a.id}/reports/ranking/')
        self.assertEqual(staff_rank.data['results'][0]['full_name'], '=Andi Juara')
        self.assertEqual(staff_rank.data['results'][0]['member_code'], 'BMB-001')
        self.assertEqual(staff_rank.data['results'][0]['class_rank'], 1)
        self.assertEqual(staff_rank.data['results'][0]['branch_rank'], 1)

    def test_student_report_export_csv_and_cross_tenant_isolation(self):
        # Student 2 can view self report, blocked on Student 1 report
        self.client.force_authenticate(user=self.student_2)
        self_rep = self.client.get(
            f'/api/organizations/{self.org_a.id}/reports/students/{self.student_2.id}/'
        )
        self.assertEqual(self_rep.status_code, 200)
        self.assertEqual(self_rep.data['overview']['avg_percentage'], 50.0)
        self.assertEqual(
            self.client.get(
                f'/api/organizations/{self.org_a.id}/reports/students/{self.student_1.id}/'
            ).status_code,
            403,
        )

        # Principal exports session CSV (Excel-safe formula sanitization checked)
        self.client.force_authenticate(user=self.principal_a)
        csv_resp = self.client.get(
            f'/api/organizations/{self.org_a.id}/sessions/{self.session.id}/export-csv/'
        )
        self.assertEqual(csv_resp.status_code, 200)
        csv_text = csv_resp.content.decode('utf-8-sig')
        self.assertIn('Peringkat Organisasi,Peringkat Kelas,NIS / Kode Anggota', csv_text)
        self.assertIn("'=Andi Juara", csv_text)
        self.assertIn('Budi Santoso', csv_text)

        # Org B admin blocked from Org A reports & CSV export
        self.client.force_authenticate(user=self.org_b_admin)
        self.assertEqual(
            self.client.get(f'/api/organizations/{self.org_a.id}/reports/overview/').status_code,
            403,
        )
        self.assertEqual(
            self.client.get(
                f'/api/organizations/{self.org_b.id}/sessions/{self.session.id}/export-csv/'
            ).status_code,
            404,
        )
