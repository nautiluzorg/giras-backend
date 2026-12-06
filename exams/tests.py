from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase
from rest_framework.test import APIClient

from questions.models import Question, QuestionVersion, QuestionVersionOption

from .models import (
    AssessmentItemSnapshot,
    AssessmentOptionSnapshot,
    AssessmentRevision,
    Exam,
)
from .services import (
    AssessmentPublishError,
    AssessmentRevisionStateError,
    publish_assessment_revision,
)


def _create_question_version(
    *,
    text='Berapakah hasil 2 + 2?',
    workflow_status=QuestionVersion.WorkflowStatus.PUBLISHED,
    question_type=Question.QuestionType.SINGLE_CHOICE,
    options=None,
    explanation='2 + 2 = 4',
):
    question = Question.objects.create(
        exam=None,
        question_text=text,
        order=1,
        question_type=question_type,
        explanation=explanation,
    )
    version = QuestionVersion.objects.create(
        question=question,
        version_number=1,
        workflow_status=workflow_status,
        question_text=text,
        question_type=question_type,
        explanation=explanation,
    )
    option_list = options if options is not None else [
        ('3', False),
        ('4', True),
    ]
    for index, (option_text, is_correct) in enumerate(option_list, start=1):
        QuestionVersionOption.objects.create(
            version=version,
            option_text=option_text,
            order=index,
            is_correct=is_correct,
        )
    return version


class AssessmentPublishAndImmutabilityTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.exam = Exam.objects.create(title='Matematika Dasar', duration=45)
        self.inactive_exam = Exam.objects.create(
            title='Arsip Ujian',
            duration=30,
            is_active=False,
        )

    def test_exam_list_and_detail_only_return_active_exams(self):
        list_response = self.client.get('/api/exams/')
        self.assertEqual(list_response.status_code, 200)
        returned_ids = [item['id'] for item in list_response.data]
        self.assertIn(self.exam.id, returned_ids)
        self.assertNotIn(self.inactive_exam.id, returned_ids)

        inactive_detail = self.client.get(f'/api/exams/{self.inactive_exam.id}/')
        self.assertEqual(inactive_detail.status_code, 404)

    def test_publish_revision_freezes_snapshots_and_retires_previous_revision(self):
        v1 = _create_question_version(text='Soal versi 1')
        v2 = _create_question_version(text='Soal versi 2', explanation='Pembahasan v2')

        rev1 = AssessmentRevision.objects.create(exam=self.exam, revision_number=1)
        published_rev1 = publish_assessment_revision(
            rev1,
            item_specs=[{'question_version': v1, 'weight': Decimal('2.000')}],
        )

        self.assertEqual(published_rev1.status, AssessmentRevision.Status.PUBLISHED)
        self.assertIsNotNone(published_rev1.published_at)
        item = published_rev1.items.get()
        self.assertEqual(item.question_type_snapshot, Question.QuestionType.SINGLE_CHOICE)
        self.assertEqual(item.question_text_snapshot, 'Soal versi 1')
        self.assertEqual(item.weight, Decimal('2.000'))
        self.assertEqual(item.options.count(), 2)

        rev2 = AssessmentRevision.objects.create(exam=self.exam, revision_number=2)
        publish_assessment_revision(rev2, item_specs=[v2])

        published_rev1.refresh_from_db()
        rev2.refresh_from_db()
        self.assertEqual(published_rev1.status, AssessmentRevision.Status.RETIRED)
        self.assertEqual(rev2.status, AssessmentRevision.Status.PUBLISHED)

    def test_publish_rejects_draft_question_version(self):
        draft_version = _create_question_version(
            workflow_status=QuestionVersion.WorkflowStatus.DRAFT,
        )
        revision = AssessmentRevision.objects.create(exam=self.exam, revision_number=1)

        with self.assertRaises(AssessmentPublishError):
            publish_assessment_revision(revision, item_specs=[draft_version])

        revision.refresh_from_db()
        self.assertEqual(revision.status, AssessmentRevision.Status.DRAFT)
        self.assertEqual(revision.items.count(), 0)

    def test_published_snapshots_cannot_be_modified_added_or_deleted(self):
        version = _create_question_version()
        revision = AssessmentRevision.objects.create(exam=self.exam, revision_number=1)
        publish_assessment_revision(revision, item_specs=[version])

        item = revision.items.get()
        option = item.options.first()

        item.question_text_snapshot = 'Diubah paksa'
        with self.assertRaises(ValidationError):
            item.save()

        with self.assertRaises(ValidationError):
            item.delete()

        option.option_text_snapshot = 'Opsi diubah'
        with self.assertRaises(ValidationError):
            option.save()

        with self.assertRaises(ValidationError):
            option.delete()

        with self.assertRaises(ValidationError):
            AssessmentItemSnapshot.objects.create(
                revision=revision,
                question_version=version,
                question_order=2,
                question_text_snapshot='Injected',
            )

        with self.assertRaises(ValidationError):
            AssessmentOptionSnapshot.objects.create(
                item=item,
                source_option=version.options.first(),
                option_text_snapshot='Injected',
                option_order=99,
            )

    def test_publish_revision_api_endpoint(self):
        version = _create_question_version(text='API publish test')
        revision = AssessmentRevision.objects.create(exam=self.exam, revision_number=1)

        response = self.client.post(
            f'/api/exams/revisions/{revision.id}/publish/',
            data={
                'items': [
                    {'question_version_id': version.id, 'weight': '1.500'},
                ],
            },
            format='json',
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['status'], AssessmentRevision.Status.PUBLISHED)
        self.assertEqual(response.data['item_count'], 1)

        # Publishing again returns 409 Conflict
        second_response = self.client.post(
            f'/api/exams/revisions/{revision.id}/publish/',
            data={},
            format='json',
        )
        self.assertEqual(second_response.status_code, 409)
        with self.assertRaises(AssessmentRevisionStateError):
            publish_assessment_revision(revision)
