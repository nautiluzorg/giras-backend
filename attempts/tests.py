from django.test import TestCase

from rest_framework.test import APIClient

from exams.models import (
    AssessmentItemSnapshot,
    AssessmentOptionSnapshot,
    AssessmentRevision,
    Exam,
)
from questions.models import Question, QuestionVersion, QuestionVersionOption

from .models import Attempt, AttemptResponse
from .services import score_attempt


class AttemptRevisionTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.exam = Exam.objects.create(
            title='Revision test exam',
            duration=60,
        )
        self.revision = AssessmentRevision.objects.create(
            exam=self.exam,
            revision_number=1,
            status=AssessmentRevision.Status.PUBLISHED,
        )

    def test_start_attempt_assigns_published_revision(self):
        response = self.client.post(
            f'/api/attempts/exams/{self.exam.id}/start/',
            format='json',
        )

        self.assertEqual(response.status_code, 201)
        attempt = Attempt.objects.get(id=response.data['id'])
        self.assertEqual(attempt.assessment_revision_id, self.revision.id)
        self.assertEqual(response.data['assessment_revision'], self.revision.id)

    def test_score_uses_immutable_option_snapshot(self):
        question = Question.objects.create(
            exam=self.exam,
            question_text='2 + 2 = ?',
            order=1,
        )
        version = QuestionVersion.objects.create(
            question=question,
            version_number=1,
            workflow_status=QuestionVersion.WorkflowStatus.PUBLISHED,
            question_text=question.question_text,
        )
        version_option_correct = QuestionVersionOption.objects.create(
            version=version,
            option_text='4',
            order=1,
            is_correct=True,
        )
        version_option_wrong = QuestionVersionOption.objects.create(
            version=version,
            option_text='5',
            order=2,
            is_correct=False,
        )
        item = AssessmentItemSnapshot.objects.create(
            revision=self.revision,
            question_version=version,
            question_order=1,
            weight=2,
            question_text_snapshot=version.question_text,
        )
        option_correct = AssessmentOptionSnapshot.objects.create(
            item=item,
            source_option=version_option_correct,
            option_text_snapshot=version_option_correct.option_text,
            option_order=1,
            is_correct_snapshot=True,
        )
        AssessmentOptionSnapshot.objects.create(
            item=item,
            source_option=version_option_wrong,
            option_text_snapshot=version_option_wrong.option_text,
            option_order=2,
            is_correct_snapshot=False,
        )
        attempt = Attempt.objects.create(
            exam=self.exam,
            assessment_revision=self.revision,
            status=Attempt.Status.SUBMITTED,
        )
        AttemptResponse.objects.create(
            attempt=attempt,
            item=item,
            selected_option=option_correct,
        )

        score = score_attempt(attempt)

        self.assertEqual(score.total_score, 2)
        self.assertEqual(score.max_score, 2)
        self.assertEqual(score.percentage, 100)
