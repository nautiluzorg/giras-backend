from django.test import TestCase
from rest_framework.test import APIClient

from exams.models import AssessmentRevision, Exam
from exams.services import publish_assessment_revision

from .models import (
    AIGenerationCandidate,
    AIGenerationRun,
    AssessmentCategory,
    CognitiveFramework,
    CognitiveLevel,
    Competency,
    KnowledgeDimension,
    LearningObjective,
    Question,
    QuestionBank,
    QuestionBankItem,
    QuestionVersion,
    QuestionVersionOption,
    Subject,
    Topic,
)
from .services.ai_generation import (
    AIGenerationValidationError,
    import_candidate_as_draft,
    validate_generation_candidate,
)


class QuestionMetadataTests(TestCase):
    def setUp(self):
        self.exam = Exam.objects.create(
            title='Metadata test exam',
            duration=60,
        )
        self.category = AssessmentCategory.objects.create(
            code='UTBK',
            name='UTBK',
        )
        self.subject = Subject.objects.create(
            code='MAT',
            name='Matematika',
        )
        self.topic = Topic.objects.create(
            subject=self.subject,
            code='ALG',
            name='Aljabar',
        )
        self.framework = CognitiveFramework.objects.create(
            code='BLOOM',
            name="Bloom's Taxonomy",
        )
        self.cognitive_level = CognitiveLevel.objects.create(
            framework=self.framework,
            code='C3',
            name='Apply',
            order=3,
        )
        self.knowledge_dimension = KnowledgeDimension.objects.create(
            code='PROCEDURAL',
            name='Procedural',
        )
        self.competency = Competency.objects.create(
            code='ALG-01',
            name='Manipulasi aljabar',
        )
        self.objective = LearningObjective.objects.create(
            code='LO-ALG-01',
            name='Menyelesaikan persamaan',
        )

    def test_existing_question_can_be_classified_without_changing_legacy_fields(self):
        question = Question.objects.create(
            exam=self.exam,
            question_text='Berapa nilai x?',
            order=1,
        )

        question.category = self.category
        question.subject = self.subject
        question.topic = self.topic
        question.cognitive_level = self.cognitive_level
        question.knowledge_dimension = self.knowledge_dimension
        question.question_type = Question.QuestionType.SINGLE_CHOICE
        question.difficulty = Question.Difficulty.MEDIUM
        question.is_ai_generated = False
        question.save()
        question.competencies.add(self.competency)
        question.learning_objectives.add(self.objective)

        question.refresh_from_db()

        self.assertEqual(question.question_text, 'Berapa nilai x?')
        self.assertEqual(question.exam_id, self.exam.id)
        self.assertEqual(question.category_id, self.category.id)
        self.assertEqual(question.subject_id, self.subject.id)
        self.assertEqual(question.topic_id, self.topic.id)
        self.assertEqual(question.cognitive_level_id, self.cognitive_level.id)
        self.assertEqual(question.knowledge_dimension_id, self.knowledge_dimension.id)
        self.assertEqual(question.question_type, Question.QuestionType.SINGLE_CHOICE)
        self.assertEqual(question.difficulty, Question.Difficulty.MEDIUM)
        self.assertIsNotNone(question.created_at)
        self.assertIsNotNone(question.updated_at)
        self.assertIn(self.competency, question.competencies.all())
        self.assertIn(self.objective, question.learning_objectives.all())

    def test_metadata_is_optional_for_legacy_question_records(self):
        question = Question.objects.create(
            exam=self.exam,
            question_text='Pertanyaan lama',
            order=1,
        )

        self.assertIsNone(question.category)
        self.assertIsNone(question.subject)
        self.assertIsNone(question.topic)
        self.assertEqual(question.question_type, Question.QuestionType.SINGLE_CHOICE)
        self.assertEqual(question.difficulty, '')

    def test_question_can_be_owned_by_a_reusable_question_bank(self):
        bank = QuestionBank.objects.create(
            code='GENERAL-MATH',
            name='General Mathematics Bank',
        )
        question = Question.objects.create(
            exam=None,
            question_text='Pertanyaan reusable',
            order=1,
        )

        membership = QuestionBankItem.objects.create(
            bank=bank,
            question=question,
        )

        self.assertEqual(membership.question_id, question.id)
        self.assertEqual(bank.items.count(), 1)
        self.assertIn('Question Bank', str(question))


class AIGenerationWorkflowTests(TestCase):
    def setUp(self):
        self.run = AIGenerationRun.objects.create(
            provider=AIGenerationRun.Provider.GOOGLE_AI_STUDIO,
            model_name='gemini-test',
        )

    def test_valid_candidate_is_imported_as_draft_question_version(self):
        candidate = AIGenerationCandidate.objects.create(
            generation_run=self.run,
            candidate_number=1,
            raw_payload={
                'question_text': 'Berapakah hasil 2 + 2?',
                'question_type': 'SINGLE_CHOICE',
                'difficulty': 'EASY',
                'options': [
                    {'option_text': '3', 'is_correct': False},
                    {'option_text': '4', 'is_correct': True},
                ],
            },
        )

        validate_generation_candidate(candidate)
        version = import_candidate_as_draft(candidate)

        version.refresh_from_db()
        candidate.refresh_from_db()
        self.assertEqual(candidate.status, AIGenerationCandidate.Status.IMPORTED)
        self.assertEqual(version.workflow_status, QuestionVersion.WorkflowStatus.DRAFT)
        self.assertTrue(version.is_ai_generated)
        self.assertEqual(version.options.count(), 2)
        self.assertTrue(version.options.get(order=2).is_correct)

    def test_invalid_candidate_is_rejected_with_validation_errors(self):
        candidate = AIGenerationCandidate.objects.create(
            generation_run=self.run,
            candidate_number=1,
            raw_payload={
                'question_text': 'Soal tanpa jawaban benar',
                'question_type': 'SINGLE_CHOICE',
                'options': [
                    {'option_text': 'A', 'is_correct': False},
                    {'option_text': 'B', 'is_correct': False},
                ],
            },
        )

        validate_generation_candidate(candidate)

        candidate.refresh_from_db()
        self.assertEqual(candidate.status, AIGenerationCandidate.Status.REJECTED)
        self.assertTrue(candidate.validation_errors)
        with self.assertRaises(AIGenerationValidationError):
            import_candidate_as_draft(candidate)


class ExamSnapshotQuestionDeliveryTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.exam = Exam.objects.create(title='Snapshot Delivery Exam', duration=30)

    def test_exam_questions_returns_409_without_published_revision(self):
        response = self.client.get(f'/api/exams/{self.exam.id}/questions/')
        self.assertEqual(response.status_code, 409)

    def test_exam_questions_reads_from_snapshot_and_hides_answer_key(self):
        question = Question.objects.create(
            exam=None,
            question_text='Teks awal',
            order=1,
        )
        version = QuestionVersion.objects.create(
            question=question,
            version_number=1,
            workflow_status=QuestionVersion.WorkflowStatus.PUBLISHED,
            question_text='Berapakah 5 x 5?',
            explanation='25',
        )
        QuestionVersionOption.objects.create(
            version=version,
            option_text='20',
            order=1,
            is_correct=False,
        )
        QuestionVersionOption.objects.create(
            version=version,
            option_text='25',
            order=2,
            is_correct=True,
        )
        revision = AssessmentRevision.objects.create(exam=self.exam, revision_number=1)
        publish_assessment_revision(revision, item_specs=[version])

        # Mutate source version after publish: delivery must still serve snapshot text
        version.question_text = 'Teks sumber diubah setelah publish'
        version.save(update_fields=['question_text'])

        response = self.client.get(f'/api/exams/{self.exam.id}/questions/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data), 1)
        item = response.data[0]
        self.assertEqual(item['question_text'], 'Berapakah 5 x 5?')
        self.assertEqual(item['question_type'], Question.QuestionType.SINGLE_CHOICE)
        self.assertNotIn('explanation', item)
        self.assertNotIn('explanation_snapshot', item)
        for option in item['options']:
            self.assertNotIn('is_correct', option)
            self.assertNotIn('is_correct_snapshot', option)
