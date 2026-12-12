import csv
import io

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from accounts.models import AuditLog, ParticipantProfile
from attempts.services import save_attempt_response, start_or_resume_attempt, submit_attempt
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
    InternalCertificate,
    TrainingEnrollment,
    TrainingModule,
    TrainingProgram,
)

User = get_user_model()


class TrainingAnalyticsAndCertificateTests(TestCase):
    def setUp(self):
        self.org_a = Organization.objects.create(
            code='KURSUS-A',
            name='Lembaga Kursus Nusantara',
            org_type=Organization.OrgType.COURSE,
        )
        self.org_b = Organization.objects.create(
            code='KURSUS-B',
            name='Lembaga Kursus Lain',
            org_type=Organization.OrgType.COURSE,
        )

        self.trainer_a = User.objects.create_user(
            username='trainer_cert_a',
            email='trainer@nusantara.id',
            password='StrongPassword123!',
        )
        OrganizationMember.objects.create(
            organization=self.org_a,
            user=self.trainer_a,
            role=OrganizationMember.Role.TRAINER,
        )

        self.trainer_b = User.objects.create_user(
            username='trainer_cert_b',
            email='trainer@lain.id',
            password='StrongPassword123!',
        )
        OrganizationMember.objects.create(
            organization=self.org_b,
            user=self.trainer_b,
            role=OrganizationMember.Role.TRAINER,
        )

        self.student_1 = User.objects.create_user(
            username='siswa_gain_1',
            email='s1@nusantara.id',
            password='StrongPassword123!',
        )
        ParticipantProfile.objects.create(
            user=self.student_1,
            full_name='Rina Kartika',
            phone_number='081111111111',
        )
        OrganizationMember.objects.create(
            organization=self.org_a,
            user=self.student_1,
            role=OrganizationMember.Role.STUDENT,
        )

        self.student_2 = User.objects.create_user(
            username='siswa_gain_2',
            email='s2@nusantara.id',
            password='StrongPassword123!',
        )
        ParticipantProfile.objects.create(
            user=self.student_2,
            full_name='=SUM(A1:A5)',  # Formula-injection payload test
            phone_number='082222222222',
        )
        OrganizationMember.objects.create(
            organization=self.org_a,
            user=self.student_2,
            role=OrganizationMember.Role.STUDENT,
        )

        self.pre_exam = self._create_exam_with_n_questions('Pre-Test SQL', 2)
        self.post_exam = self._create_exam_with_n_questions('Post-Test SQL', 2)
        self.mod_exam = self._create_exam_with_n_questions('Kuis Modul JOIN', 1)

        self.program = TrainingProgram.objects.create(
            organization=self.org_a,
            code='SQL-PRO',
            title='SQL & Database Design Preparation',
            category_label='Database',
            level_label='Menengah',
            status=TrainingProgram.Status.ACTIVE,
            pre_test_exam=self.pre_exam,
            post_test_exam=self.post_exam,
            passing_percentage=70,
        )
        TrainingModule.objects.create(
            program=self.program,
            module_order=1,
            title='Kuis JOIN & Agregasi',
            module_type=TrainingModule.ModuleType.QUIZ,
            exam=self.mod_exam,
            min_passing_percentage=70,
            is_required=True,
        )

        self.enr_1 = TrainingEnrollment.objects.create(
            organization=self.org_a,
            program=self.program,
            user=self.student_1,
            participant_level='Menengah',
        )
        self.enr_2 = TrainingEnrollment.objects.create(
            organization=self.org_a,
            program=self.program,
            user=self.student_2,
            participant_level='Dasar',
        )

    def _create_exam_with_n_questions(self, title: str, count: int) -> Exam:
        specs = []
        for idx in range(1, count + 1):
            qv = create_manual_question(
                {
                    'question_text': f'{title} Soal #{idx}',
                    'question_type': Question.QuestionType.SINGLE_CHOICE,
                    'difficulty': Question.Difficulty.EASY,
                    'options': [
                        {'option_text': 'Benar', 'is_correct': True, 'order': 1},
                        {'option_text': 'Salah', 'is_correct': False, 'order': 2},
                    ],
                },
                author=self.trainer_a,
                organization=self.org_a,
                visibility=ContentVisibility.ORG_PRIVATE,
            )
            submit_version_for_review(qv, actor=self.trainer_a)
            review_question_version(
                qv,
                reviewer=self.trainer_a,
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
            publish_question_version(qv, actor=self.trainer_a)
            specs.append({'question_version_id': qv.id, 'weight': '1'})

        exam = Exam.objects.create(
            title=title,
            duration=30,
            is_free=True,
            organization=self.org_a,
            visibility=ExamVisibility.ORG_ONLY,
            assessment_status=AssessmentStatus.ORGANIZATION_CUSTOM,
        )
        draft = create_draft_revision(exam, created_by=self.trainer_a)
        publish_assessment_revision(draft, item_specs=specs)
        return exam

    def _complete_exam(self, exam: Exam, user, *, num_correct: int):
        attempt, _ = start_or_resume_attempt(
            exam,
            participant_id=user.id,
            user=user,
            resume_if_active=True,
        )
        items = list(
            attempt.assessment_revision.items.prefetch_related('options').order_by('question_order')
        )
        for idx, item in enumerate(items):
            want_correct = idx < num_correct
            opt = next(o for o in item.options.all() if o.is_correct_snapshot is want_correct)
            save_attempt_response(attempt, item_id=item.id, selected_option_id=opt.id)
        submit_attempt(attempt)
        return attempt

    def test_learning_gain_analytics_hake_gain_eligibility_and_csv_export(self):
        # Student 1: Pre 50%, Mod 100%, Post 100% -> Abs Gain +50%, Norm Gain 100%
        self._complete_exam(self.pre_exam, self.student_1, num_correct=1)
        self._complete_exam(self.mod_exam, self.student_1, num_correct=1)
        self._complete_exam(self.post_exam, self.student_1, num_correct=2)

        # Student 2: Pre 50%, Mod not done, Post 50% -> Abs Gain 0%, Norm Gain 0%
        self._complete_exam(self.pre_exam, self.student_2, num_correct=1)
        self._complete_exam(self.post_exam, self.student_2, num_correct=1)

        analytics_url = f'/api/organizations/{self.org_a.id}/trainings/{self.program.id}/analytics/'
        csv_url = f'{analytics_url}export-csv/'
        client = APIClient()

        # Non-trainer & cross-tenant denied
        client.force_authenticate(user=self.student_1)
        self.assertEqual(client.get(analytics_url).status_code, 403)
        client.force_authenticate(user=self.trainer_b)
        self.assertEqual(client.get(analytics_url).status_code, 403)

        # Trainer gets analytics
        client.force_authenticate(user=self.trainer_a)
        res = client.get(analytics_url)
        self.assertEqual(res.status_code, 200)
        summary = res.data['summary']
        self.assertEqual(summary['total_enrollments'], 2)
        self.assertEqual(summary['paired_count'], 2)
        self.assertEqual(summary['average_pre_test_percentage'], 50.0)
        self.assertEqual(summary['average_post_test_percentage'], 75.0)
        self.assertEqual(summary['average_absolute_gain'], 25.0)
        self.assertEqual(summary['average_normalized_gain_percentage'], 50.0)
        self.assertEqual(summary['improved_count'], 1)
        self.assertEqual(summary['passed_post_test_count'], 1)
        self.assertEqual(summary['pass_rate_percentage'], 50.0)

        p1, p2 = res.data['participants'][0], res.data['participants'][1]
        self.assertEqual(p1['enrollment_id'], self.enr_1.id)
        self.assertEqual(p1['absolute_gain'], 50.0)
        self.assertEqual(p1['normalized_gain_percentage'], 100.0)
        self.assertTrue(p1['certificate_eligible'])
        self.assertEqual(p1['ineligibility_reasons'], [])

        self.assertEqual(p2['enrollment_id'], self.enr_2.id)
        self.assertEqual(p2['absolute_gain'], 0.0)
        self.assertFalse(p2['certificate_eligible'])
        self.assertEqual(len(p2['ineligibility_reasons']), 2)

        # CSV Export + Formula-Injection Sanitization
        res_csv = client.get(csv_url)
        self.assertEqual(res_csv.status_code, 200)
        raw = res_csv.content.decode('utf-8')
        self.assertTrue(raw.startswith('\ufeff'))
        rows = list(csv.reader(io.StringIO(raw.lstrip('\ufeff'))))
        self.assertEqual(len(rows), 3)
        headers = rows[0]
        row_s2 = rows[2]
        self.assertEqual(row_s2[headers.index('Nama Lengkap')], "'=SUM(A1:A5)")
        self.assertIn('BUKAN sertifikasi profesi resmi', row_s2[headers.index('Catatan Kepatuhan')])

    def test_certificate_issue_eligibility_force_my_certificates_revoke_and_public_verify(self):
        # Student 1 meets all criteria; Student 2 does not
        self._complete_exam(self.pre_exam, self.student_1, num_correct=1)
        self._complete_exam(self.mod_exam, self.student_1, num_correct=1)
        self._complete_exam(self.post_exam, self.student_1, num_correct=2)

        cert_url = f'/api/organizations/{self.org_a.id}/trainings/{self.program.id}/certificates/'
        client = APIClient()
        client.force_authenticate(user=self.trainer_a)

        # Ineligible student 2 rejected without force
        res_ineligible = client.post(
            cert_url,
            {'enrollment_ids': [self.enr_2.id]},
            format='json',
        )
        self.assertEqual(res_ineligible.status_code, 400)

        # Eligible student 1 issued successfully
        res_issue = client.post(
            cert_url,
            {
                'enrollment_ids': [self.enr_1.id],
                'signatory_name': 'Dr. Hendra Wijaya',
                'signatory_title': 'Direktur Akademik',
            },
            format='json',
        )
        self.assertEqual(res_issue.status_code, 201)
        self.assertEqual(res_issue.data['issued_count'], 1)
        cert_data = res_issue.data['certificates'][0]
        cert_id = cert_data['id']
        cert_code = cert_data['certificate_code']
        self.assertFalse(cert_data['is_official_certification'])
        self.assertIn('BUKAN sertifikasi profesi resmi', cert_data['effective_disclaimer'])
        self.assertEqual(cert_data['recipient_name'], 'Rina Kartika')

        # Enrollment auto-marked COMPLETED & AuditLog created
        self.enr_1.refresh_from_db()
        self.assertEqual(self.enr_1.status, TrainingEnrollment.Status.COMPLETED)
        self.assertIsNotNone(self.enr_1.completed_at)
        self.assertTrue(
            AuditLog.objects.filter(
                action=AuditLog.Action.CERTIFICATE_ISSUED,
                target_id=str(cert_id),
            ).exists()
        )

        # Duplicate issue skipped cleanly
        res_dup = client.post(
            cert_url,
            {'enrollment_ids': [self.enr_1.id]},
            format='json',
        )
        self.assertEqual(res_dup.status_code, 201)
        self.assertEqual(res_dup.data['issued_count'], 0)
        self.assertEqual(res_dup.data['skipped_count'], 1)

        # Force override works for student 2 (non-CBT / trainer override)
        res_force = client.post(
            cert_url,
            {'enrollment_ids': [self.enr_2.id], 'force': True},
            format='json',
        )
        self.assertEqual(res_force.status_code, 201)
        self.assertEqual(res_force.data['issued_count'], 1)

        # Participant views own certificates
        client.force_authenticate(user=self.student_1)
        res_my = client.get(f'/api/organizations/{self.org_a.id}/my-certificates/')
        self.assertEqual(res_my.status_code, 200)
        self.assertEqual(len(res_my.data), 1)
        self.assertEqual(res_my.data[0]['certificate_code'], cert_code)

        # Public verification (unauthenticated!) returns valid status, disclaimer & ZERO sensitive PII
        anon = APIClient()
        res_pub = anon.get(f'/api/certificates/verify/{cert_code}/')
        self.assertEqual(res_pub.status_code, 200)
        self.assertTrue(res_pub.data['is_valid'])
        self.assertFalse(res_pub.data['is_official_certification'])
        self.assertEqual(res_pub.data['recipient_name'], 'Rina Kartika')
        self.assertEqual(res_pub.data['organization_name'], 'Lembaga Kursus Nusantara')
        self.assertIn('BUKAN sertifikasi profesi resmi', res_pub.data['effective_disclaimer'])
        self.assertNotIn('email', res_pub.data)
        self.assertNotIn('phone_number', res_pub.data)

        # Unknown certificate code -> 404
        self.assertEqual(anon.get('/api/certificates/verify/CERT-UNKNOWN-0000/').status_code, 404)

        # Cross-tenant revoke denied
        revoke_url = f'/api/organizations/{self.org_a.id}/certificates/{cert_id}/revoke/'
        client.force_authenticate(user=self.trainer_b)
        self.assertEqual(client.post(revoke_url, {}, format='json').status_code, 403)

        # Trainer A revokes certificate
        client.force_authenticate(user=self.trainer_a)
        res_rev = client.post(
            revoke_url,
            {'reason': 'Koreksi administratif data peserta'},
            format='json',
        )
        self.assertEqual(res_rev.status_code, 200)
        self.assertEqual(res_rev.data['status'], InternalCertificate.Status.REVOKED)
        self.assertTrue(
            AuditLog.objects.filter(
                action=AuditLog.Action.CERTIFICATE_REVOKED,
                target_id=str(cert_id),
            ).exists()
        )

        # Public verification now shows REVOKED & is_valid=False
        res_pub_rev = anon.get(f'/api/certificates/verify/{cert_code}/')
        self.assertEqual(res_pub_rev.status_code, 200)
        self.assertFalse(res_pub_rev.data['is_valid'])
        self.assertEqual(res_pub_rev.data['status'], 'REVOKED')
        self.assertEqual(res_pub_rev.data['revoked_reason'], 'Koreksi administratif data peserta')
