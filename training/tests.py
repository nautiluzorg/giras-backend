from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from accounts.models import AuditLog
from attempts.services import save_attempt_response, start_or_resume_attempt, submit_attempt
from exams.models import AssessmentStatus, Exam, ExamVisibility
from exams.services import create_draft_revision, publish_assessment_revision
from organizations.models import (
    ClassGroup,
    ClassGroupMember,
    Organization,
    OrganizationMember,
)
from questions.models import ContentVisibility, Question
from questions.services.authoring import create_manual_question
from questions.services.review import (
    publish_question_version,
    review_question_version,
    submit_version_for_review,
)

from .models import TrainingEnrollment, TrainingModule, TrainingProgram

User = get_user_model()


class TrainingFoundationTests(TestCase):
    def setUp(self):
        self.org_a = Organization.objects.create(
            code='LPK-ALPHA',
            name='Lembaga Pelatihan Alpha',
            org_type=Organization.OrgType.COURSE,
        )
        self.org_b = Organization.objects.create(
            code='LPK-BETA',
            name='Lembaga Pelatihan Beta',
            org_type=Organization.OrgType.COURSE,
        )

        self.trainer_a = User.objects.create_user(
            username='trainer_a',
            email='trainer_a@lpk.id',
            password='StrongPassword123!',
        )
        OrganizationMember.objects.create(
            organization=self.org_a,
            user=self.trainer_a,
            role=OrganizationMember.Role.TRAINER,
        )

        self.trainer_b = User.objects.create_user(
            username='trainer_b',
            email='trainer_b@lpk.id',
            password='StrongPassword123!',
        )
        OrganizationMember.objects.create(
            organization=self.org_b,
            user=self.trainer_b,
            role=OrganizationMember.Role.TRAINER,
        )

        self.hr_a = User.objects.create_user(
            username='hr_a',
            email='hr_a@lpk.id',
            password='StrongPassword123!',
        )
        OrganizationMember.objects.create(
            organization=self.org_a,
            user=self.hr_a,
            role=OrganizationMember.Role.HR_RECRUITER,
        )

        self.student_1 = User.objects.create_user(
            username='peserta_kursus_1',
            email='p1@lpk.id',
            password='StrongPassword123!',
        )
        self.member_s1 = OrganizationMember.objects.create(
            organization=self.org_a,
            user=self.student_1,
            role=OrganizationMember.Role.STUDENT,
        )

        self.student_2 = User.objects.create_user(
            username='peserta_kursus_2',
            email='p2@lpk.id',
            password='StrongPassword123!',
        )
        self.member_s2 = OrganizationMember.objects.create(
            organization=self.org_a,
            user=self.student_2,
            role=OrganizationMember.Role.STUDENT,
        )

        self.student_other_org = User.objects.create_user(
            username='peserta_org_b',
            email='pb@lpk.id',
            password='StrongPassword123!',
        )
        OrganizationMember.objects.create(
            organization=self.org_b,
            user=self.student_other_org,
            role=OrganizationMember.Role.STUDENT,
        )

        self.batch_a = ClassGroup.objects.create(
            organization=self.org_a,
            code='BATCH-01',
            name='Batch 1 Excel & Data',
            group_type=ClassGroup.GroupType.BATCH,
        )
        ClassGroupMember.objects.create(class_group=self.batch_a, member=self.member_s1)
        ClassGroupMember.objects.create(class_group=self.batch_a, member=self.member_s2)

        self.batch_b = ClassGroup.objects.create(
            organization=self.org_b,
            code='BATCH-B',
            name='Batch Org B',
            group_type=ClassGroup.GroupType.BATCH,
        )

        self.pre_exam = self._create_published_org_exam(
            org=self.org_a,
            title='Pre-Test Excel Dasar',
            question_text='Fungsi untuk menjumlahkan rentang sel adalah?',
        )
        self.mod_exam = self._create_published_org_exam(
            org=self.org_a,
            title='Kuis Modul 1 Formula',
            question_text='Fungsi rata-rata di Excel adalah?',
        )
        self.post_exam = self._create_published_org_exam(
            org=self.org_a,
            title='Post-Test Excel Dasar',
            question_text='Fungsi pencarian vertikal di Excel adalah?',
        )
        self.other_org_exam = self._create_published_org_exam(
            org=self.org_b,
            title='Exam Milik Org B',
            question_text='Soal org B?',
        )

    def _create_published_org_exam(self, *, org, title, question_text):
        author = self.trainer_a if org.id == self.org_a.id else self.trainer_b
        qv = create_manual_question(
            {
                'question_text': question_text,
                'question_type': Question.QuestionType.SINGLE_CHOICE,
                'difficulty': Question.Difficulty.EASY,
                'options': [
                    {'option_text': 'Jawaban Benar', 'is_correct': True, 'order': 1},
                    {'option_text': 'Jawaban Salah', 'is_correct': False, 'order': 2},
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
        publish_assessment_revision(
            draft,
            item_specs=[{'question_version_id': qv.id, 'weight': '1'}],
        )
        return exam

    def _complete_exam_for_user(self, exam: Exam, user, *, correct: bool):
        attempt, _ = start_or_resume_attempt(
            exam,
            participant_id=user.id,
            user=user,
            resume_if_active=True,
        )
        item = attempt.assessment_revision.items.prefetch_related('options').first()
        opt = next(o for o in item.options.all() if o.is_correct_snapshot is correct)
        save_attempt_response(attempt, item_id=item.id, selected_option_id=opt.id)
        submit_attempt(attempt)
        return attempt

    def test_program_and_module_crud_validations_audit_and_rbac(self):
        client = APIClient()
        base_url = f'/api/organizations/{self.org_a.id}/trainings/'

        # HR_RECRUITER and STUDENT cannot manage training programs
        for forbidden_user in (self.hr_a, self.student_1, self.trainer_b):
            client.force_authenticate(user=forbidden_user)
            self.assertEqual(client.get(base_url).status_code, 403)

        client.force_authenticate(user=self.trainer_a)

        # Reject same exam for pre and post
        res_same = client.post(
            base_url,
            {
                'code': 'EXCEL-BAD',
                'title': 'Bad Program',
                'pre_test_exam': self.pre_exam.id,
                'post_test_exam': self.pre_exam.id,
            },
            format='json',
        )
        self.assertEqual(res_same.status_code, 400)

        # Reject cross-org exam
        res_cross = client.post(
            base_url,
            {
                'code': 'EXCEL-CROSS',
                'title': 'Cross Org Exam',
                'pre_test_exam': self.other_org_exam.id,
            },
            format='json',
        )
        self.assertEqual(res_cross.status_code, 400)

        # Create valid program
        res_create = client.post(
            base_url,
            {
                'code': 'excel-101',
                'title': 'Pelatihan Excel & Analisis Data',
                'category_label': 'Microsoft Office',
                'level_label': 'Pemula - Batch 1',
                'status': TrainingProgram.Status.ACTIVE,
                'pre_test_exam': self.pre_exam.id,
                'post_test_exam': self.post_exam.id,
                'passing_percentage': '75.00',
            },
            format='json',
        )
        self.assertEqual(res_create.status_code, 201)
        prog_id = res_create.data['id']
        self.assertEqual(res_create.data['code'], 'EXCEL-101')
        self.assertTrue(
            AuditLog.objects.filter(
                action=AuditLog.Action.TRAINING_PROGRAM_CREATED,
                target_id=str(prog_id),
            ).exists()
        )

        # Update program
        res_patch = client.patch(
            f'{base_url}{prog_id}/',
            {'passing_percentage': '80.00'},
            format='json',
        )
        self.assertEqual(res_patch.status_code, 200)
        self.assertEqual(res_patch.data['passing_percentage'], '80.00')
        self.assertTrue(
            AuditLog.objects.filter(
                action=AuditLog.Action.TRAINING_PROGRAM_UPDATED,
                target_id=str(prog_id),
            ).exists()
        )

        # Create modules (CBT QUIZ + Non-CBT PRACTICAL_EVAL)
        mod_url = f'{base_url}{prog_id}/modules/'
        res_m1 = client.post(
            mod_url,
            {
                'module_order': 1,
                'title': 'Kuis Formula Dasar',
                'module_type': TrainingModule.ModuleType.QUIZ,
                'exam': self.mod_exam.id,
                'min_passing_percentage': '70.00',
            },
            format='json',
        )
        self.assertEqual(res_m1.status_code, 201)
        m1_id = res_m1.data['id']

        # Duplicate order rejected
        res_m_dup = client.post(
            mod_url,
            {'module_order': 1, 'title': 'Duplikat Order'},
            format='json',
        )
        self.assertEqual(res_m_dup.status_code, 400)

        res_m2 = client.post(
            mod_url,
            {
                'module_order': 2,
                'title': 'Praktik Presentasi Dashboard (Non-CBT)',
                'module_type': TrainingModule.ModuleType.PRACTICAL_EVAL,
            },
            format='json',
        )
        self.assertEqual(res_m2.status_code, 201)

        # Patch & delete module
        res_m1_patch = client.patch(
            f'{mod_url}{m1_id}/',
            {'title': 'Kuis Formula Dasar (Updated)'},
            format='json',
        )
        self.assertEqual(res_m1_patch.status_code, 200)
        self.assertEqual(client.delete(f'{mod_url}{res_m2.data["id"]}/').status_code, 204)

    def test_enroll_individual_and_class_group_with_tenant_isolation(self):
        program = TrainingProgram.objects.create(
            organization=self.org_a,
            code='PY-BASIC',
            title='Python Dasar',
            status=TrainingProgram.Status.ACTIVE,
        )
        client = APIClient()
        client.force_authenticate(user=self.trainer_a)
        enr_url = f'/api/organizations/{self.org_a.id}/trainings/{program.id}/enrollments/'

        # Reject enrolling user from another org
        res_non_member = client.post(
            enr_url,
            {'user_ids': [self.student_other_org.id]},
            format='json',
        )
        self.assertEqual(res_non_member.status_code, 400)

        # Reject class_group from another org
        res_other_cg = client.post(
            enr_url,
            {'class_group': self.batch_b.id},
            format='json',
        )
        self.assertEqual(res_other_cg.status_code, 400)

        # Bulk enroll via class_group
        res_cg = client.post(
            enr_url,
            {'class_group': self.batch_a.id, 'participant_level': 'Level 1'},
            format='json',
        )
        self.assertEqual(res_cg.status_code, 201)
        self.assertEqual(res_cg.data['created_count'], 2)
        self.assertEqual(res_cg.data['skipped_count'], 0)
        self.assertTrue(
            AuditLog.objects.filter(
                action=AuditLog.Action.TRAINING_ENROLLMENT_CREATED,
                target_id=str(program.id),
            ).exists()
        )

        # Idempotent re-enroll skips existing
        res_repeat = client.post(
            enr_url,
            {'user_ids': [self.student_1.id, self.student_2.id]},
            format='json',
        )
        self.assertEqual(res_repeat.status_code, 201)
        self.assertEqual(res_repeat.data['created_count'], 0)
        self.assertEqual(res_repeat.data['skipped_count'], 2)

        # Update enrollment status -> COMPLETED auto-sets completed_at
        enr_id = res_cg.data['enrollments'][0]['id']
        res_patch = client.patch(
            f'{enr_url}{enr_id}/',
            {'status': TrainingEnrollment.Status.COMPLETED, 'participant_level': 'Level 2'},
            format='json',
        )
        self.assertEqual(res_patch.status_code, 200)
        self.assertIsNotNone(res_patch.data['completed_at'])
        self.assertEqual(res_patch.data['participant_level'], 'Level 2')

        # Delete enrollment
        self.assertEqual(client.delete(f'{enr_url}{enr_id}/').status_code, 204)
        self.assertEqual(TrainingEnrollment.objects.filter(program=program).count(), 1)

    def test_my_trainings_and_progress_sync_pre_module_post_tests(self):
        program = TrainingProgram.objects.create(
            organization=self.org_a,
            code='DATA-01',
            title='Bootcamp Data Analytics',
            category_label='Data Analytics',
            level_label='Menengah',
            status=TrainingProgram.Status.ACTIVE,
            pre_test_exam=self.pre_exam,
            post_test_exam=self.post_exam,
            passing_percentage=75,
        )
        TrainingModule.objects.create(
            program=program,
            module_order=1,
            title='Kuis Formula',
            module_type=TrainingModule.ModuleType.QUIZ,
            exam=self.mod_exam,
            min_passing_percentage=70,
            is_required=True,
        )
        TrainingModule.objects.create(
            program=program,
            module_order=2,
            title='Proyek Praktik Akhir',
            module_type=TrainingModule.ModuleType.PRACTICAL_EVAL,
            is_required=True,
        )
        enrollment = TrainingEnrollment.objects.create(
            organization=self.org_a,
            program=program,
            user=self.student_1,
            participant_level='Intermediate',
        )

        # Student 1 completes pre-test (0%), module quiz (100%), and post-test (100%)
        pre_att = self._complete_exam_for_user(self.pre_exam, self.student_1, correct=False)
        self._complete_exam_for_user(self.mod_exam, self.student_1, correct=True)
        post_att = self._complete_exam_for_user(self.post_exam, self.student_1, correct=True)

        my_url = f'/api/organizations/{self.org_a.id}/my-trainings/'
        client = APIClient()

        # Cross-tenant user denied
        client.force_authenticate(user=self.student_other_org)
        self.assertEqual(client.get(my_url).status_code, 403)

        # Unenrolled student 2 sees empty list
        client.force_authenticate(user=self.student_2)
        res_s2 = client.get(my_url)
        self.assertEqual(res_s2.status_code, 200)
        self.assertEqual(res_s2.data, [])

        # Enrolled student 1 sees complete synced progress
        client.force_authenticate(user=self.student_1)
        res_s1 = client.get(my_url)
        self.assertEqual(res_s1.status_code, 200)
        self.assertEqual(len(res_s1.data), 1)
        item = res_s1.data[0]
        self.assertEqual(item['program_code'], 'DATA-01')
        self.assertEqual(item['pre_test']['percentage'], 0.0)
        self.assertEqual(item['post_test']['percentage'], 100.0)
        self.assertTrue(item['post_test']['meets_threshold'])
        self.assertTrue(bool(item['post_test']['effective_disclaimer']))
        self.assertEqual(item['score_delta_percentage'], 100.0)
        self.assertEqual(item['completed_required_modules'], 1)
        self.assertEqual(item['total_required_cbt_modules'], 1)
        self.assertEqual(len(item['modules']), 2)
        self.assertFalse(item['modules'][0]['is_non_cbt'])
        self.assertTrue(item['modules'][1]['is_non_cbt'])

        # Verify FK links persisted on TrainingEnrollment
        enrollment.refresh_from_db()
        self.assertEqual(enrollment.pre_test_attempt_id, pre_att.id)
        self.assertEqual(enrollment.post_test_attempt_id, post_att.id)

        # Trainer enrollment list also exposes synced pre/post/delta percentages
        client.force_authenticate(user=self.trainer_a)
        res_list = client.get(
            f'/api/organizations/{self.org_a.id}/trainings/{program.id}/enrollments/'
        )
        self.assertEqual(res_list.status_code, 200)
        row = res_list.data['results'][0]
        self.assertEqual(row['pre_test_percentage'], 0.0)
        self.assertEqual(row['post_test_percentage'], 100.0)
        self.assertEqual(row['score_delta_percentage'], 100.0)
