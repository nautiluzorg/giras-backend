from django.contrib.auth import get_user_model
from rest_framework.test import APIClient, APITestCase

from attempts.models import Attempt
from config.permissions import (
    ROLE_ADMIN,
    ROLE_AUTHOR,
    ROLE_PARTICIPANT,
    ROLE_REVIEWER,
    assign_role,
    ensure_default_roles,
)
from exams.models import AssessmentItemSnapshot, Exam
from exams.services import create_draft_revision, publish_assessment_revision
from questions.models import (
    Question,
    QuestionAuditLog,
    QuestionIssueReport,
    QuestionStatusHistory,
    QuestionVersion,
    QuestionVersionOption,
)

User = get_user_model()


class QuestionIssueReportTests(APITestCase):
    def setUp(self):
        ensure_default_roles()

        self.admin = User.objects.create_user(username='issue_admin', password='Password123!')
        assign_role(self.admin, ROLE_ADMIN)

        self.reviewer = User.objects.create_user(username='issue_reviewer', password='Password123!')
        assign_role(self.reviewer, ROLE_REVIEWER)

        self.author = User.objects.create_user(username='issue_author', password='Password123!')
        assign_role(self.author, ROLE_AUTHOR)

        self.participant = User.objects.create_user(
            username='issue_peserta_1',
            password='Password123!',
        )
        assign_role(self.participant, ROLE_PARTICIPANT)

        self.other_participant = User.objects.create_user(
            username='issue_peserta_2',
            password='Password123!',
        )
        assign_role(self.other_participant, ROLE_PARTICIPANT)

        self.admin_client = APIClient()
        self.admin_client.force_authenticate(user=self.admin)

        self.reviewer_client = APIClient()
        self.reviewer_client.force_authenticate(user=self.reviewer)

        self.author_client = APIClient()
        self.author_client.force_authenticate(user=self.author)

        self.participant_client = APIClient()
        self.participant_client.force_authenticate(user=self.participant)

        self.other_participant_client = APIClient()
        self.other_participant_client.force_authenticate(user=self.other_participant)

        # Create published QuestionVersion used in a PUBLISHED AssessmentRevision
        self.exam = Exam.objects.create(title='Simulasi Persiapan TKA Issue', duration=60, is_free=True)
        self.question = Question.objects.create(
            exam=self.exam,
            code='Q-ISSUE-001',
            question_text='Berapakah hasil 2 + 2?',
            question_type=Question.QuestionType.SINGLE_CHOICE,
            order=1,
        )
        self.version = QuestionVersion.objects.create(
            question=self.question,
            version_number=1,
            question_text=self.question.question_text,
            question_type=Question.QuestionType.SINGLE_CHOICE,
            workflow_status=QuestionVersion.WorkflowStatus.PUBLISHED,
        )
        QuestionVersionOption.objects.create(
            version=self.version,
            option_text='3',
            order=1,
            is_correct=False,
        )
        QuestionVersionOption.objects.create(
            version=self.version,
            option_text='4',
            order=2,
            is_correct=True,
        )

        draft_rev = create_draft_revision(self.exam, created_by=self.admin)
        self.published_revision = publish_assessment_revision(
            draft_rev,
            item_specs=[{'question_version_id': self.version.id}],
        )
        self.item_snapshot = self.published_revision.items.first()

        # Second standalone question NOT used in any active revision
        self.unused_question = Question.objects.create(
            code='Q-ISSUE-UNUSED',
            question_text='Ibu kota provinsi Jawa Tengah adalah?',
            question_type=Question.QuestionType.SINGLE_CHOICE,
            order=1,
        )
        self.unused_version = QuestionVersion.objects.create(
            question=self.unused_question,
            version_number=1,
            question_text=self.unused_question.question_text,
            question_type=Question.QuestionType.SINGLE_CHOICE,
            workflow_status=QuestionVersion.WorkflowStatus.PUBLISHED,
        )

        # Participant attempts
        self.in_progress_attempt = Attempt.objects.create(
            exam=self.exam,
            assessment_revision=self.published_revision,
            participant_id=self.participant.id,
            status=Attempt.Status.IN_PROGRESS,
        )
        self.submitted_attempt = Attempt.objects.create(
            exam=self.exam,
            assessment_revision=self.published_revision,
            participant_id=self.participant.id,
            status=Attempt.Status.SUBMITTED,
        )

    def test_participant_reporting_guards_and_duplicate_prevention(self):
        # 1. Participant cannot report directly by question_version_id without attempt/item
        direct_res = self.participant_client.post(
            '/api/questions/issues/',
            data={
                'question_version_id': self.version.id,
                'issue_type': QuestionIssueReport.IssueType.TYPO,
                'description': 'Mencoba lapor langsung ke bank soal tanpa attempt.',
            },
            format='json',
        )
        self.assertEqual(direct_res.status_code, 400)

        # 2. Participant cannot report during IN_PROGRESS attempt -> 409
        in_prog_res = self.participant_client.post(
            '/api/questions/issues/',
            data={
                'attempt_id': self.in_progress_attempt.id,
                'assessment_item_id': self.item_snapshot.id,
                'issue_type': QuestionIssueReport.IssueType.TYPO,
                'description': 'Ada typo pada soal saat masih mengerjakan.',
            },
            format='json',
        )
        self.assertEqual(in_prog_res.status_code, 409)

        # 3. Other participant cannot report using someone else's attempt -> 403
        other_res = self.other_participant_client.post(
            '/api/questions/issues/',
            data={
                'attempt_id': self.submitted_attempt.id,
                'assessment_item_id': self.item_snapshot.id,
                'issue_type': QuestionIssueReport.IssueType.WRONG_KEY,
                'description': 'Kunci jawaban kelihatannya salah pada nomor ini.',
            },
            format='json',
        )
        self.assertEqual(other_res.status_code, 403)

        # 4. Participant reports from own SUBMITTED attempt -> 201
        ok_res = self.participant_client.post(
            '/api/questions/issues/',
            data={
                'attempt_id': self.submitted_attempt.id,
                'assessment_item_id': self.item_snapshot.id,
                'issue_type': QuestionIssueReport.IssueType.WRONG_KEY,
                'description': 'Kunci jawaban dan pembahasan tidak konsisten pada soal ini.',
            },
            format='json',
        )
        self.assertEqual(ok_res.status_code, 201)
        self.assertEqual(ok_res.data['question_code'], 'Q-ISSUE-001')
        self.assertEqual(ok_res.data['report_status'], QuestionIssueReport.ReportStatus.OPEN)
        self.assertTrue(ok_res.data['is_used_in_active_revision'])
        self.assertEqual(len(ok_res.data['active_revision_usages']), 1)
        self.assertEqual(
            ok_res.data['active_revision_usages'][0]['revision_id'],
            self.published_revision.id,
        )

        # 5. Audit log recorded
        self.assertTrue(
            QuestionAuditLog.objects.filter(
                question=self.question,
                version=self.version,
                action=QuestionAuditLog.Action.ISSUE_REPORTED,
                actor=self.participant,
            ).exists()
        )

        # 6. Duplicate open report by same user for same version & issue_type -> 409
        dup_res = self.participant_client.post(
            '/api/questions/issues/',
            data={
                'attempt_id': self.submitted_attempt.id,
                'assessment_item_id': self.item_snapshot.id,
                'issue_type': QuestionIssueReport.IssueType.WRONG_KEY,
                'description': 'Laporan duplikat dengan jenis masalah yang sama persis.',
            },
            format='json',
        )
        self.assertEqual(dup_res.status_code, 409)

    def test_staff_queue_visibility_filters_and_version_detail_indicators(self):
        # Participant creates report on active-revision version
        part_res = self.participant_client.post(
            '/api/questions/issues/',
            data={
                'attempt_id': self.submitted_attempt.id,
                'assessment_item_id': self.item_snapshot.id,
                'issue_type': QuestionIssueReport.IssueType.AMBIGUOUS,
                'description': 'Kalimat soal menimbulkan dua tafsir yang berbeda.',
            },
            format='json',
        )
        self.assertEqual(part_res.status_code, 201)
        part_report_id = part_res.data['id']

        # Author creates report directly on unused version
        author_res = self.author_client.post(
            '/api/questions/issues/',
            data={
                'question_version_id': self.unused_version.id,
                'issue_type': QuestionIssueReport.IssueType.SOURCE_COPYRIGHT,
                'description': 'Perlu verifikasi izin sumber referensi pada soal ini.',
            },
            format='json',
        )
        self.assertEqual(author_res.status_code, 201)
        self.assertFalse(author_res.data['is_used_in_active_revision'])
        self.assertEqual(author_res.data['active_revision_usages'], [])
        author_report_id = author_res.data['id']

        # Participant only sees own reports; blocked from viewing author's report detail
        part_list = self.participant_client.get('/api/questions/issues/')
        self.assertEqual(part_list.status_code, 200)
        self.assertEqual(part_list.data['count'], 1)
        self.assertEqual(part_list.data['results'][0]['id'], part_report_id)
        self.assertEqual(
            self.participant_client.get(f'/api/questions/issues/{author_report_id}/').status_code,
            403,
        )

        # Reviewer sees full queue and can filter by in_active_revision & issue_type
        rev_all = self.reviewer_client.get('/api/questions/issues/')
        self.assertEqual(rev_all.status_code, 200)
        self.assertEqual(rev_all.data['count'], 2)

        rev_active = self.reviewer_client.get('/api/questions/issues/?in_active_revision=true')
        self.assertEqual(rev_active.status_code, 200)
        self.assertEqual(rev_active.data['count'], 1)
        self.assertEqual(rev_active.data['results'][0]['id'], part_report_id)

        rev_inactive = self.reviewer_client.get('/api/questions/issues/?in_active_revision=false')
        self.assertEqual(rev_inactive.status_code, 200)
        self.assertEqual(rev_inactive.data['count'], 1)
        self.assertEqual(rev_inactive.data['results'][0]['id'], author_report_id)

        rev_search = self.reviewer_client.get('/api/questions/issues/?search=Q-ISSUE-001')
        self.assertEqual(rev_search.status_code, 200)
        self.assertEqual(rev_search.data['count'], 1)

        # QuestionVersion detail endpoint includes additive active-usage & open_issue_count
        qv_detail = self.reviewer_client.get(f'/api/questions/versions/{self.version.id}/')
        self.assertEqual(qv_detail.status_code, 200)
        self.assertEqual(qv_detail.data['open_issue_count'], 1)
        self.assertTrue(qv_detail.data['is_used_in_active_revision'])
        self.assertEqual(len(qv_detail.data['active_revision_usages']), 1)

    def test_reviewer_resolution_and_safe_retirement_preserves_published_snapshot(self):
        create_res = self.participant_client.post(
            '/api/questions/issues/',
            data={
                'attempt_id': self.submitted_attempt.id,
                'assessment_item_id': self.item_snapshot.id,
                'issue_type': QuestionIssueReport.IssueType.WRONG_KEY,
                'description': 'Kunci jawaban terbalik dan perlu penarikan versi soal.',
            },
            format='json',
        )
        self.assertEqual(create_res.status_code, 201)
        report_id = create_res.data['id']

        # Participant & Author cannot PATCH issue status -> 403
        self.assertEqual(
            self.participant_client.patch(
                f'/api/questions/issues/{report_id}/',
                data={'report_status': QuestionIssueReport.ReportStatus.IN_REVIEW},
                format='json',
            ).status_code,
            403,
        )
        self.assertEqual(
            self.author_client.patch(
                f'/api/questions/issues/{report_id}/',
                data={'report_status': QuestionIssueReport.ReportStatus.IN_REVIEW},
                format='json',
            ).status_code,
            403,
        )

        # Retire flag rejected unless transitioning to RESOLVED -> 400
        bad_retire = self.reviewer_client.patch(
            f'/api/questions/issues/{report_id}/',
            data={
                'report_status': QuestionIssueReport.ReportStatus.IN_REVIEW,
                'retire_version': True,
            },
            format='json',
        )
        self.assertEqual(bad_retire.status_code, 400)

        # Move to IN_REVIEW
        in_review = self.reviewer_client.patch(
            f'/api/questions/issues/{report_id}/',
            data={
                'report_status': QuestionIssueReport.ReportStatus.IN_REVIEW,
                'resolution_notes': 'Sedang diverifikasi oleh tim konten.',
            },
            format='json',
        )
        self.assertEqual(in_review.status_code, 200)
        self.assertFalse(in_review.data['version_retired'])
        self.assertEqual(
            in_review.data['report']['report_status'],
            QuestionIssueReport.ReportStatus.IN_REVIEW,
        )

        # Resolve with retire_version=True -> retires QuestionVersion safely & flags active revision
        resolved = self.reviewer_client.patch(
            f'/api/questions/issues/{report_id}/',
            data={
                'report_status': QuestionIssueReport.ReportStatus.RESOLVED,
                'resolution_notes': 'Kunci keliru terkonfirmasi; versi ditarik untuk revisi v2.',
                'retire_version': True,
            },
            format='json',
        )
        self.assertEqual(resolved.status_code, 200)
        self.assertTrue(resolved.data['version_retired'])
        self.assertEqual(
            resolved.data['report']['report_status'],
            QuestionIssueReport.ReportStatus.RESOLVED,
        )
        self.assertEqual(resolved.data['report']['resolved_by'], self.reviewer.id)
        self.assertIsNotNone(resolved.data['report']['resolved_at'])
        self.assertEqual(len(resolved.data['active_revision_usages']), 1)

        # QuestionVersion is now RETIRED, status history & audit log recorded
        self.version.refresh_from_db()
        self.assertEqual(self.version.workflow_status, QuestionVersion.WorkflowStatus.RETIRED)
        self.assertTrue(
            QuestionStatusHistory.objects.filter(
                version=self.version,
                to_status=QuestionVersion.WorkflowStatus.RETIRED,
            ).exists()
        )
        self.assertTrue(
            QuestionAuditLog.objects.filter(
                version=self.version,
                action=QuestionAuditLog.Action.ISSUE_RESOLVED,
            ).exists()
        )

        # Immutable snapshot on published revision remains intact for historical attempts
        self.assertTrue(AssessmentItemSnapshot.objects.filter(pk=self.item_snapshot.pk).exists())

        # Further transitions from RESOLVED are rejected -> 409
        reopen = self.admin_client.patch(
            f'/api/questions/issues/{report_id}/',
            data={'report_status': QuestionIssueReport.ReportStatus.DISMISSED},
            format='json',
        )
        self.assertEqual(reopen.status_code, 409)
