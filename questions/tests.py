from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from config.permissions import (
    ROLE_ADMIN,
    ROLE_AUTHOR,
    ROLE_PARTICIPANT,
    ROLE_REVIEWER,
    assign_role,
)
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
    LearningIndicator,
    LearningObjective,
    Question,
    QuestionAuditLog,
    QuestionBank,
    QuestionBankItem,
    QuestionReview,
    QuestionSource,
    QuestionStatusHistory,
    QuestionStimulus,
    QuestionVersion,
    QuestionVersionOption,
    Subject,
    Tag,
    Topic,
)
from .services.ai_generation import (
    AIGenerationValidationError,
    import_candidate_as_draft,
    normalize_question_payload,
    validate_generation_candidate,
)
from .services.providers import (
    AIProviderConfigurationError,
    AIProviderError,
    GeneratedOptionSchema,
    GeneratedQuestionBatchSchema,
    GeneratedQuestionSchema,
    run_google_ai_generation,
)

User = get_user_model()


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
        self.author = User.objects.create_user(username='author_snap', password='password123')
        assign_role(self.author, ROLE_AUTHOR)
        self.participant = User.objects.create_user(username='part_snap', password='password123')
        assign_role(self.participant, ROLE_PARTICIPANT)
        self.client.force_authenticate(user=self.author)
        self.exam = Exam.objects.create(title='Snapshot Delivery Exam', duration=30)

    def test_participant_cannot_peek_exam_questions_directly(self):
        participant_client = APIClient()
        participant_client.force_authenticate(user=self.participant)
        res = participant_client.get(f'/api/exams/{self.exam.id}/questions/')
        self.assertEqual(res.status_code, 403)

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


class _FakeGeminiModels:
    def __init__(self, response=None, error=None):
        self._response = response
        self._error = error
        self.calls = []

    def generate_content(self, **kwargs):
        self.calls.append(kwargs)
        if self._error is not None:
            raise self._error
        return self._response


class _FakeGeminiClient:
    def __init__(self, response=None, error=None):
        self.models = _FakeGeminiModels(response=response, error=error)


class AIGenerationProviderAndReviewWorkflowTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.author = User.objects.create_user(
            username='author1',
            password='password123',
        )
        assign_role(self.author, ROLE_AUTHOR)
        self.reviewer = User.objects.create_user(
            username='reviewer1',
            password='password123',
        )
        assign_role(self.reviewer, ROLE_REVIEWER)
        self.admin = User.objects.create_user(
            username='admin1',
            password='password123',
        )
        assign_role(self.admin, ROLE_ADMIN)
        self.participant = User.objects.create_user(
            username='participant1',
            password='password123',
        )
        assign_role(self.participant, ROLE_PARTICIPANT)
        self.client.force_authenticate(user=self.author)
        self.subject = Subject.objects.create(code='MAT-AI', name='Matematika')
        self.topic = Topic.objects.create(
            subject=self.subject,
            code='ALG-AI',
            name='Aljabar Linear',
        )
        self.bank = QuestionBank.objects.create(
            code='BANK-AI',
            name='Bank Soal AI',
        )

    def test_validation_rejects_string_boolean_duplicate_options_and_bad_true_false(self):
        run = AIGenerationRun.objects.create(
            provider=AIGenerationRun.Provider.GOOGLE_AI_STUDIO,
            model_name='gemini-test',
        )

        # String "false" must NOT coerce to True
        c_str_bool = AIGenerationCandidate.objects.create(
            generation_run=run,
            candidate_number=1,
            raw_payload={
                'question_text': 'Tes boolean string',
                'question_type': 'SINGLE_CHOICE',
                'options': [
                    {'option_text': 'A', 'is_correct': 'false'},
                    {'option_text': 'B', 'is_correct': True},
                ],
            },
        )
        validate_generation_candidate(c_str_bool)
        self.assertEqual(c_str_bool.status, AIGenerationCandidate.Status.REJECTED)

        # Duplicate option texts must be rejected
        c_dup = AIGenerationCandidate.objects.create(
            generation_run=run,
            candidate_number=2,
            raw_payload={
                'question_text': 'Tes duplikat opsi',
                'question_type': 'SINGLE_CHOICE',
                'options': [
                    {'option_text': '4', 'is_correct': True},
                    {'option_text': ' 4 ', 'is_correct': False},
                ],
            },
        )
        validate_generation_candidate(c_dup)
        self.assertEqual(c_dup.status, AIGenerationCandidate.Status.REJECTED)

        # TRUE_FALSE with 3 options must be rejected
        c_tf = AIGenerationCandidate.objects.create(
            generation_run=run,
            candidate_number=3,
            raw_payload={
                'question_text': 'Bumi itu bulat.',
                'question_type': 'TRUE_FALSE',
                'options': [
                    {'option_text': 'Benar', 'is_correct': True},
                    {'option_text': 'Salah', 'is_correct': False},
                    {'option_text': 'Ragu', 'is_correct': False},
                ],
            },
        )
        validate_generation_candidate(c_tf)
        self.assertEqual(c_tf.status, AIGenerationCandidate.Status.REJECTED)

    @override_settings(GEMINI_API_KEY='')
    def test_missing_api_key_raises_configuration_error_and_returns_503(self):
        with patch.dict('os.environ', {'GEMINI_API_KEY': ''}):
            with self.assertRaises(AIProviderConfigurationError):
                run_google_ai_generation({'subject': 'Matematika', 'topic': 'Aljabar'})

            res = self.client.post(
                '/api/questions/ai-generation/',
                data={
                    'subject': 'Matematika',
                    'topic': 'Aljabar',
                    'quantity': 2,
                },
                format='json',
            )
            self.assertEqual(res.status_code, 503)

    def test_ai_generation_endpoint_rejects_client_api_key(self):
        res = self.client.post(
            '/api/questions/ai-generation/',
            data={
                'api_key': 'secret-from-client',
                'subject': 'Matematika',
                'topic': 'Aljabar',
            },
            format='json',
        )
        self.assertEqual(res.status_code, 400)

    def test_google_ai_provider_imports_valid_drafts_with_metadata_and_records_failures(self):
        batch = GeneratedQuestionBatchSchema(
            questions=[
                GeneratedQuestionSchema(
                    question_text='Jika 2x = 10, berapakah nilai x?',
                    question_type='SINGLE_CHOICE',
                    difficulty='EASY',
                    language='id',
                    explanation='10 dibagi 2 sama dengan 5.',
                    options=[
                        GeneratedOptionSchema(option_text='4', is_correct=False),
                        GeneratedOptionSchema(option_text='5', is_correct=True),
                        GeneratedOptionSchema(option_text='6', is_correct=False),
                        GeneratedOptionSchema(option_text='8', is_correct=False),
                    ],
                ),
                GeneratedQuestionSchema(
                    question_text='Soal cacat tanpa kunci benar',
                    question_type='SINGLE_CHOICE',
                    difficulty='EASY',
                    language='id',
                    explanation='',
                    options=[
                        GeneratedOptionSchema(option_text='A', is_correct=False),
                        GeneratedOptionSchema(option_text='B', is_correct=False),
                    ],
                ),
            ],
        )
        fake_response = SimpleNamespace(parsed=batch, text=batch.model_dump_json(), response_id='req-123')
        fake_client = _FakeGeminiClient(response=fake_response)

        run = run_google_ai_generation(
            {
                'subject': 'Matematika',
                'topic': 'Aljabar Linear',
                'quantity': 2,
                'question_type': 'SINGLE_CHOICE',
                'difficulty': 'EASY',
                'language': 'id',
                'subject_id': self.subject.id,
                'topic_id': self.topic.id,
                'question_bank_id': self.bank.id,
            },
            created_by=self.reviewer,
            client=fake_client,
        )

        self.assertEqual(run.status, AIGenerationRun.Status.COMPLETED)
        self.assertEqual(run.provider_request_id, 'req-123')
        self.assertEqual(run.candidate_count, 2)
        self.assertEqual(len(fake_client.models.calls), 1)

        c1 = run.candidates.get(candidate_number=1)
        c2 = run.candidates.get(candidate_number=2)
        self.assertEqual(c1.status, AIGenerationCandidate.Status.IMPORTED)
        self.assertEqual(c2.status, AIGenerationCandidate.Status.REJECTED)
        self.assertIsNotNone(c1.question_version)

        version = c1.question_version
        self.assertEqual(version.workflow_status, QuestionVersion.WorkflowStatus.DRAFT)
        self.assertEqual(version.subject_id, self.subject.id)
        self.assertEqual(version.topic_id, self.topic.id)
        self.assertEqual(version.source.source_type, QuestionSource.SourceType.AI_GENERATED)
        self.assertTrue(QuestionBankItem.objects.filter(bank=self.bank, question=version.question).exists())
        self.assertTrue(QuestionStatusHistory.objects.filter(version=version, to_status='DRAFT').exists())
        self.assertTrue(
            QuestionAuditLog.objects.filter(version=version, action=QuestionAuditLog.Action.IMPORTED).exists()
        )

        # Provider error persists FAILED run status
        failing_client = _FakeGeminiClient(error=RuntimeError('Quota exceeded'))
        with self.assertRaises(AIProviderError):
            run_google_ai_generation(
                {'subject': 'Matematika', 'topic': 'Aljabar', 'quantity': 1},
                client=failing_client,
            )
        failed_run = AIGenerationRun.objects.filter(status=AIGenerationRun.Status.FAILED).first()
        self.assertIsNotNone(failed_run)
        self.assertIn('Quota exceeded', failed_run.error_message)

    def test_end_to_end_ai_generate_review_publish_snapshot_and_participant_attempt(self):
        batch = GeneratedQuestionBatchSchema(
            questions=[
                GeneratedQuestionSchema(
                    question_text='Berapakah hasil 7 + 8?',
                    question_type='SINGLE_CHOICE',
                    difficulty='EASY',
                    language='id',
                    explanation='7 + 8 = 15.',
                    options=[
                        GeneratedOptionSchema(option_text='14', is_correct=False),
                        GeneratedOptionSchema(option_text='15', is_correct=True),
                        GeneratedOptionSchema(option_text='16', is_correct=False),
                        GeneratedOptionSchema(option_text='17', is_correct=False),
                    ],
                ),
            ],
        )
        fake_response = SimpleNamespace(parsed=batch, text=batch.model_dump_json(), response_id='req-e2e')
        fake_client = _FakeGeminiClient(response=fake_response)

        with patch(
            'questions.services.providers.google_ai_studio._build_default_client',
            return_value=fake_client,
        ), override_settings(GEMINI_API_KEY='test-key'):
            gen_res = self.client.post(
                '/api/questions/ai-generation/',
                data={
                    'subject': 'Matematika',
                    'topic': 'Aritmatika',
                    'quantity': 1,
                    'difficulty': 'EASY',
                    'question_type': 'SINGLE_CHOICE',
                    'language': 'id',
                    'subject_id': self.subject.id,
                },
                format='json',
            )

        self.assertEqual(gen_res.status_code, 201)
        run_id = gen_res.data['id']
        version_id = gen_res.data['candidates'][0]['question_version']
        self.assertIsNotNone(version_id)

        # Inspect run via GET detail endpoint
        run_detail = self.client.get(f'/api/questions/ai-generation/{run_id}/')
        self.assertEqual(run_detail.status_code, 200)
        self.assertEqual(run_detail.data['status'], AIGenerationRun.Status.COMPLETED)

        # Filter versions list
        list_res = self.client.get('/api/questions/versions/?workflow_status=DRAFT&is_ai_generated=true')
        self.assertEqual(list_res.status_code, 200)
        self.assertIn(version_id, [row['id'] for row in list_res.data['results']])

        # Participant cannot invoke AI generation (403)
        part_client = APIClient()
        part_client.force_authenticate(user=self.participant)
        self.assertEqual(
            part_client.post(
                '/api/questions/ai-generation/',
                data={'subject': 'Matematika', 'topic': 'Aritmatika'},
                format='json',
            ).status_code,
            403,
        )

        # Cannot publish DRAFT directly without review approval
        reviewer_client = APIClient()
        reviewer_client.force_authenticate(user=self.reviewer)
        direct_pub = reviewer_client.post(
            f'/api/questions/versions/{version_id}/publish/',
            format='json',
        )
        self.assertEqual(direct_pub.status_code, 409)

        # Author submits for review; Author CANNOT review/approve own question (403)
        sub1 = self.client.post(
            f'/api/questions/versions/{version_id}/submit-review/',
            data={'comment': 'Mohon dicek'},
            format='json',
        )
        self.assertEqual(sub1.status_code, 200)
        self.assertEqual(sub1.data['workflow_status'], QuestionVersion.WorkflowStatus.PENDING_REVIEW)
        self.assertEqual(
            self.client.post(
                f'/api/questions/versions/{version_id}/reviews/',
                data={'decision': QuestionReview.Decision.APPROVED},
                format='json',
            ).status_code,
            403,
        )

        rev_req = reviewer_client.post(
            f'/api/questions/versions/{version_id}/reviews/',
            data={
                'decision': QuestionReview.Decision.REVISION_REQUIRED,
                'comments': 'Cek ulang distraktor',
                'content_accuracy_score': 4,
            },
            format='json',
        )
        self.assertEqual(rev_req.status_code, 201)
        self.assertEqual(rev_req.data['review']['reviewer'], self.reviewer.id)
        self.assertEqual(
            rev_req.data['version']['workflow_status'],
            QuestionVersion.WorkflowStatus.REVISION_REQUIRED,
        )

        sub2 = self.client.post(f'/api/questions/versions/{version_id}/submit-review/', format='json')
        self.assertEqual(sub2.status_code, 200)

        approve_res = reviewer_client.post(
            f'/api/questions/versions/{version_id}/reviews/',
            data={
                'decision': QuestionReview.Decision.APPROVED,
                'comments': 'Sudah valid',
                'content_accuracy_score': 5,
                'answer_key_accuracy_score': 5,
                'reference_verified': True,
            },
            format='json',
        )
        self.assertEqual(approve_res.status_code, 201)
        self.assertEqual(
            approve_res.data['version']['workflow_status'],
            QuestionVersion.WorkflowStatus.APPROVED,
        )

        pub_q = reviewer_client.post(
            f'/api/questions/versions/{version_id}/publish/',
            format='json',
        )
        self.assertEqual(pub_q.status_code, 200)
        self.assertEqual(pub_q.data['workflow_status'], QuestionVersion.WorkflowStatus.PUBLISHED)
        self.assertGreaterEqual(len(pub_q.data['status_history']), 5)

        # Admin publishes into Exam revision snapshot; Participant takes and submits exam
        admin_client = APIClient()
        admin_client.force_authenticate(user=self.admin)
        exam = Exam.objects.create(title='Ujian AI End-to-End', duration=30)
        revision = AssessmentRevision.objects.create(exam=exam, revision_number=1)
        pub_rev = admin_client.post(
            f'/api/exams/revisions/{revision.id}/publish/',
            data={'items': [{'question_version_id': version_id, 'weight': '10.000'}]},
            format='json',
        )
        self.assertEqual(pub_rev.status_code, 200)

        start = part_client.post(f'/api/attempts/exams/{exam.id}/start/', format='json')
        self.assertEqual(start.status_code, 201)
        attempt_id = start.data['id']

        qs = part_client.get(f'/api/attempts/{attempt_id}/questions/')
        self.assertEqual(qs.status_code, 200)
        item_id = qs.data[0]['id']
        correct_opt_id = next(opt['id'] for opt in qs.data[0]['options'] if opt['option_text'] == '15')

        part_client.post(
            f'/api/attempts/{attempt_id}/responses/',
            data={'item_id': item_id, 'selected_option_id': correct_opt_id},
            format='json',
        )
        submit = part_client.post(f'/api/attempts/{attempt_id}/submit/', format='json')
        self.assertEqual(submit.status_code, 200)
        self.assertEqual(submit.data['score']['total_score'], '10.000')
        self.assertEqual(submit.data['score']['percentage'], '100.000')

        # Retire question version (does not break already-published exam snapshot!)
        retire = reviewer_client.post(
            f'/api/questions/versions/{version_id}/retire/',
            format='json',
        )
        self.assertEqual(retire.status_code, 200)
        self.assertEqual(retire.data['workflow_status'], QuestionVersion.WorkflowStatus.RETIRED)

    def test_manual_question_authoring_edit_guard_and_version_branching(self):
        # Author creates a manual question -> v1 DRAFT
        create_res = self.client.post(
            '/api/questions/',
            data={
                'question_text': 'Berapakah 10 + 5?',
                'question_type': 'SINGLE_CHOICE',
                'difficulty': 'EASY',
                'explanation': '10 + 5 = 15',
                'subject_id': self.subject.id,
                'question_bank_id': self.bank.id,
                'options': [
                    {'option_text': '14', 'is_correct': False},
                    {'option_text': '15', 'is_correct': True},
                ],
            },
            format='json',
        )
        self.assertEqual(create_res.status_code, 201)
        v1_id = create_res.data['id']
        question_id = create_res.data['question']
        self.assertEqual(create_res.data['version_number'], 1)
        self.assertEqual(create_res.data['workflow_status'], QuestionVersion.WorkflowStatus.DRAFT)
        self.assertFalse(create_res.data['is_ai_generated'])

        # Author can edit DRAFT version
        patch_res = self.client.patch(
            f'/api/questions/versions/{v1_id}/',
            data={
                'question_text': 'Berapakah hasil 10 + 5?',
                'options': [
                    {'option_text': '12', 'is_correct': False},
                    {'option_text': '15', 'is_correct': True},
                    {'option_text': '18', 'is_correct': False},
                ],
            },
            format='json',
        )
        self.assertEqual(patch_res.status_code, 200)
        self.assertEqual(patch_res.data['question_text'], 'Berapakah hasil 10 + 5?')
        self.assertEqual(len(patch_res.data['options']), 3)

        # Submit -> Approve -> Publish v1
        self.client.post(f'/api/questions/versions/{v1_id}/submit-review/', format='json')
        reviewer_client = APIClient()
        reviewer_client.force_authenticate(user=self.reviewer)
        reviewer_client.post(
            f'/api/questions/versions/{v1_id}/reviews/',
            data={'decision': QuestionReview.Decision.APPROVED},
            format='json',
        )
        reviewer_client.post(f'/api/questions/versions/{v1_id}/publish/', format='json')

        # Editing PUBLISHED version must return 409 Conflict
        blocked_edit = self.client.patch(
            f'/api/questions/versions/{v1_id}/',
            data={'question_text': 'Tidak boleh diubah'},
            format='json',
        )
        self.assertEqual(blocked_edit.status_code, 409)

        # Branch v2 in DRAFT from v1
        branch_res = self.client.post(
            f'/api/questions/{question_id}/versions/',
            data={'revision_reason': 'Perbaikan redaksi soal'},
            format='json',
        )
        self.assertEqual(branch_res.status_code, 201)
        self.assertEqual(branch_res.data['version_number'], 2)
        self.assertEqual(branch_res.data['workflow_status'], QuestionVersion.WorkflowStatus.DRAFT)
        self.assertEqual(len(branch_res.data['options']), 3)

        # Publishing v2 synchronizes parent Question summary fields (SSoT)
        v2_id = branch_res.data['id']
        self.client.patch(
            f'/api/questions/versions/{v2_id}/',
            data={'question_text': 'Berapakah hasil 10 + 5 (versi 2)?'},
            format='json',
        )
        self.client.post(f'/api/questions/versions/{v2_id}/submit-review/', format='json')
        reviewer_client.post(
            f'/api/questions/versions/{v2_id}/reviews/',
            data={'decision': QuestionReview.Decision.APPROVED},
            format='json',
        )
        reviewer_client.post(f'/api/questions/versions/{v2_id}/publish/', format='json')
        parent_question = Question.objects.get(pk=question_id)
        self.assertEqual(parent_question.question_text, 'Berapakah hasil 10 + 5 (versi 2)?')
        self.assertEqual(parent_question.published_version.id, v2_id)

    @override_settings(GEMINI_API_KEY='test-key')
    def test_ai_generation_async_mode_returns_202_accepted(self):
        with patch('questions.views.dispatch_background_task') as mock_dispatch:
            res = self.client.post(
                '/api/questions/ai-generation/',
                data={
                    'subject': 'Matematika',
                    'topic': 'Aljabar',
                    'quantity': 2,
                    'async_mode': True,
                },
                format='json',
            )
        self.assertEqual(res.status_code, 202)
        self.assertEqual(res.data['status'], AIGenerationRun.Status.PENDING)
        self.assertEqual(mock_dispatch.call_count, 1)

    def test_weighted_tkp_ai_generation_persists_option_scores_and_category(self):
        from decimal import Decimal

        category = AssessmentCategory.objects.create(code='CPNS-TEST', name='CPNS SKD')
        batch = GeneratedQuestionBatchSchema(
            questions=[
                GeneratedQuestionSchema(
                    question_text='Saat antrean pelayanan membludak, sikap Anda adalah...',
                    question_type='SINGLE_CHOICE',
                    difficulty='MEDIUM',
                    language='id',
                    explanation='Opsi terbaik mengutamakan pelayanan prima dan koordinasi tim.',
                    options=[
                        GeneratedOptionSchema(option_text='Menambah loket bersama tim', is_correct=True, option_score=5),
                        GeneratedOptionSchema(option_text='Tetap melayani sesuai urutan', is_correct=False, option_score=4),
                        GeneratedOptionSchema(option_text='Meminta warga menunggu sabar', is_correct=False, option_score=3),
                        GeneratedOptionSchema(option_text='Melaporkan ke atasan saja', is_correct=False, option_score=2),
                        GeneratedOptionSchema(option_text='Menutup loket lebih cepat', is_correct=False, option_score=1),
                    ],
                )
            ]
        )
        fake_client = _FakeGeminiClient(
            response=SimpleNamespace(parsed=batch, response_id='resp-tkp-1')
        )
        run = run_google_ai_generation(
            {
                'subject': 'Tes Karakteristik Pribadi (TKP)',
                'topic': 'Pelayanan Publik',
                'quantity': 1,
                'question_type': 'SINGLE_CHOICE',
                'option_count': 5,
                'weighted_scoring': True,
                'use_katex': False,
                'exam_profile': 'CPNS_TKP',
                'category_id': category.id,
                'question_bank_id': self.bank.id,
            },
            created_by=self.author,
            client=fake_client,
        )
        self.assertEqual(run.status, AIGenerationRun.Status.COMPLETED)
        self.assertIn('Skoring Berbobot (Model TKP CPNS)', run.prompt_text)
        self.assertIn('CPNS_TKP', run.prompt_text)

        candidate = run.candidates.get()
        self.assertEqual(candidate.status, AIGenerationCandidate.Status.IMPORTED)
        version = candidate.question_version
        self.assertEqual(version.category_id, category.id)
        scores = list(version.options.order_by('order').values_list('option_score', flat=True))
        self.assertEqual(
            scores,
            [Decimal('5.000'), Decimal('4.000'), Decimal('3.000'), Decimal('2.000'), Decimal('1.000')],
        )
        self.assertTrue(
            QuestionBankItem.objects.filter(bank=self.bank, question=version.question).exists()
        )

    def test_partial_option_scores_are_rejected_and_weighted_non_single_choice_is_400(self):
        run = AIGenerationRun.objects.create(
            provider=AIGenerationRun.Provider.GOOGLE_AI_STUDIO,
            model_name='gemini-test',
        )
        candidate = AIGenerationCandidate.objects.create(
            generation_run=run,
            candidate_number=1,
            raw_payload={
                'question_text': 'Soal TKP rusak sebagian',
                'question_type': 'SINGLE_CHOICE',
                'options': [
                    {'option_text': 'Opsi A', 'is_correct': True, 'option_score': 5},
                    {'option_text': 'Opsi B', 'is_correct': False, 'option_score': None},
                ],
            },
        )
        validate_generation_candidate(candidate)
        candidate.refresh_from_db()
        self.assertEqual(candidate.status, AIGenerationCandidate.Status.REJECTED)

        res = self.client.post(
            '/api/questions/ai-generation/',
            data={
                'subject': 'TKP',
                'topic': 'Pelayanan',
                'quantity': 1,
                'question_type': 'ESSAY',
                'weighted_scoring': True,
            },
            format='json',
        )
        self.assertEqual(res.status_code, 400)

    @override_settings(GEMINI_API_KEY='secret-do-not-leak', GEMINI_MODEL='gemini-2.5-flash')
    def test_question_metadata_endpoint_returns_safe_status_and_blocks_participants(self):
        AssessmentCategory.objects.create(code='UTBK-META', name='UTBK-SNBT')
        res = self.client.get('/api/questions/metadata/')
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.data['ai_configured'])
        self.assertEqual(res.data['ai_model'], 'gemini-2.5-flash')
        self.assertNotIn('secret-do-not-leak', str(res.data))
        self.assertTrue(any(c['code'] == 'UTBK-META' for c in res.data['categories']))
        self.assertTrue(any(b['code'] == 'BANK-AI' for b in res.data['question_banks']))

        participant_client = APIClient()
        participant_client.force_authenticate(user=self.participant)
        forbidden = participant_client.get('/api/questions/metadata/')
        self.assertEqual(forbidden.status_code, 403)


class QuestionAuthoringPreservationTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.author = User.objects.create_user(
            username='author_preserve',
            password='password123',
        )
        assign_role(self.author, ROLE_AUTHOR)
        self.client.force_authenticate(user=self.author)

    def _create_question_with_version(
        self,
        *,
        question_text='Soal awal',
        question_type=Question.QuestionType.SINGLE_CHOICE,
        media_url='',
        stimulus=None,
        expected_answer_text='',
        numerical_tolerance=None,
        options=None,
    ):
        question = Question.objects.create(
            exam=None,
            question_text=question_text,
            order=1,
            question_type=question_type,
            difficulty=Question.Difficulty.MEDIUM,
            author=self.author,
        )
        version = QuestionVersion.objects.create(
            question=question,
            version_number=1,
            workflow_status=QuestionVersion.WorkflowStatus.DRAFT,
            question_text=question_text,
            media_url=media_url,
            stimulus=stimulus,
            expected_answer_text=expected_answer_text,
            numerical_tolerance=numerical_tolerance,
            question_type=question_type,
            difficulty=Question.Difficulty.MEDIUM,
            author=self.author,
        )
        if options:
            QuestionVersionOption.objects.bulk_create([
                QuestionVersionOption(
                    version=version,
                    option_text=opt['option_text'],
                    media_url=opt.get('media_url', ''),
                    order=idx,
                    is_correct=opt.get('is_correct', False),
                    option_score=opt.get('option_score'),
                )
                for idx, opt in enumerate(options, start=1)
            ])
        return question, version

    def test_tkp_option_scores_preserved_on_update_and_branch(self):
        question, v1 = self._create_question_with_version(
            question_text='Sikap pelayanan publik Anda adalah...',
            options=[
                {'option_text': 'Opsi 5', 'is_correct': False, 'option_score': Decimal('5.000')},
                {'option_text': 'Opsi 4', 'is_correct': False, 'option_score': Decimal('4.000')},
                {'option_text': 'Opsi 3', 'is_correct': False, 'option_score': Decimal('3.000')},
                {'option_text': 'Opsi 2', 'is_correct': False, 'option_score': Decimal('2.000')},
                {'option_text': 'Opsi 1', 'is_correct': False, 'option_score': Decimal('1.000')},
            ],
        )

        # 1. Edit text only (without sending options) must succeed & preserve scores
        res_text = self.client.patch(
            f'/api/questions/versions/{v1.id}/',
            data={'question_text': 'Sikap pelayanan publik (revisi redaksi)?'},
            format='json',
        )
        self.assertEqual(res_text.status_code, 200)
        self.assertEqual(
            list(v1.options.order_by('order').values_list('option_score', flat=True)),
            [
                Decimal('5.000'),
                Decimal('4.000'),
                Decimal('3.000'),
                Decimal('2.000'),
                Decimal('1.000'),
            ],
        )

        # 2. Edit options with updated weighted scores must persist option_score
        res_opts = self.client.patch(
            f'/api/questions/versions/{v1.id}/',
            data={
                'options': [
                    {'option_text': 'Opsi 5 baru', 'is_correct': True, 'option_score': '5.000'},
                    {'option_text': 'Opsi 4 baru', 'is_correct': False, 'option_score': '4.500'},
                    {'option_text': 'Opsi 3 baru', 'is_correct': False, 'option_score': '3.000'},
                    {'option_text': 'Opsi 2 baru', 'is_correct': False, 'option_score': '2.000'},
                    {'option_text': 'Opsi 1 baru', 'is_correct': False, 'option_score': '1.000'},
                ],
            },
            format='json',
        )
        self.assertEqual(res_opts.status_code, 200)
        self.assertEqual(
            list(v1.options.order_by('order').values_list('option_score', flat=True)),
            [
                Decimal('5.000'),
                Decimal('4.500'),
                Decimal('3.000'),
                Decimal('2.000'),
                Decimal('1.000'),
            ],
        )

        # 3. Branching to v2 must preserve all option_score values
        branch_res = self.client.post(
            f'/api/questions/{question.id}/versions/',
            data={'revision_reason': 'Buat versi 2 soal TKP'},
            format='json',
        )
        self.assertEqual(branch_res.status_code, 201)
        v2 = QuestionVersion.objects.get(pk=branch_res.data['id'])
        self.assertEqual(
            list(v2.options.order_by('order').values_list('option_score', flat=True)),
            [
                Decimal('5.000'),
                Decimal('4.500'),
                Decimal('3.000'),
                Decimal('2.000'),
                Decimal('1.000'),
            ],
        )

    def test_question_and_option_media_url_preserved_on_update_and_branch(self):
        question, v1 = self._create_question_with_version(
            question_text='Perhatikan grafik berikut.',
            media_url='https://cdn.giras.id/media/grafik-1.webp',
            options=[
                {
                    'option_text': 'Grafik A',
                    'media_url': 'https://cdn.giras.id/media/opt-a.webp',
                    'is_correct': True,
                },
                {
                    'option_text': 'Grafik B',
                    'media_url': 'https://cdn.giras.id/media/opt-b.webp',
                    'is_correct': False,
                },
            ],
        )

        # 1. Update media_url on question and options
        res_patch = self.client.patch(
            f'/api/questions/versions/{v1.id}/',
            data={
                'media_url': 'https://cdn.giras.id/media/grafik-2.webp',
                'options': [
                    {
                        'option_text': 'Grafik A revisi',
                        'media_url': 'https://cdn.giras.id/media/opt-a2.webp',
                        'is_correct': True,
                    },
                    {
                        'option_text': 'Grafik B revisi',
                        'media_url': 'https://cdn.giras.id/media/opt-b2.webp',
                        'is_correct': False,
                    },
                ],
            },
            format='json',
        )
        self.assertEqual(res_patch.status_code, 200)
        v1.refresh_from_db()
        self.assertEqual(v1.media_url, 'https://cdn.giras.id/media/grafik-2.webp')
        self.assertEqual(res_patch.data['media_url'], 'https://cdn.giras.id/media/grafik-2.webp')
        self.assertEqual(
            list(v1.options.order_by('order').values_list('media_url', flat=True)),
            [
                'https://cdn.giras.id/media/opt-a2.webp',
                'https://cdn.giras.id/media/opt-b2.webp',
            ],
        )

        # 2. Branch to v2 must preserve media_url on question and every option
        branch_res = self.client.post(
            f'/api/questions/{question.id}/versions/',
            data={'revision_reason': 'Cabang soal bergambar'},
            format='json',
        )
        self.assertEqual(branch_res.status_code, 201)
        v2 = QuestionVersion.objects.get(pk=branch_res.data['id'])
        self.assertEqual(v2.media_url, 'https://cdn.giras.id/media/grafik-2.webp')
        self.assertEqual(branch_res.data['media_url'], 'https://cdn.giras.id/media/grafik-2.webp')
        self.assertEqual(
            list(v2.options.order_by('order').values_list('media_url', flat=True)),
            [
                'https://cdn.giras.id/media/opt-a2.webp',
                'https://cdn.giras.id/media/opt-b2.webp',
            ],
        )

    def test_stimulus_preserved_and_updatable_on_update_and_branch(self):
        stimulus_1 = QuestionStimulus.objects.create(
            title='Wacana Energi 1',
            content='Teks wacana pertama.',
            created_by=self.author,
        )
        stimulus_2 = QuestionStimulus.objects.create(
            title='Wacana Energi 2',
            content='Teks wacana kedua.',
            created_by=self.author,
        )
        question, v1 = self._create_question_with_version(
            question_text='Berdasarkan wacana di atas, kesimpulannya adalah...',
            stimulus=stimulus_1,
            options=[
                {'option_text': 'Kesimpulan A', 'is_correct': True},
                {'option_text': 'Kesimpulan B', 'is_correct': False},
            ],
        )

        # 1. Update stimulus_id to stimulus_2
        res_patch = self.client.patch(
            f'/api/questions/versions/{v1.id}/',
            data={'stimulus_id': stimulus_2.id},
            format='json',
        )
        self.assertEqual(res_patch.status_code, 200)
        v1.refresh_from_db()
        self.assertEqual(v1.stimulus_id, stimulus_2.id)
        self.assertEqual(res_patch.data['stimulus'], stimulus_2.id)

        # 2. Invalid stimulus_id returns 400
        res_bad = self.client.patch(
            f'/api/questions/versions/{v1.id}/',
            data={'stimulus_id': 999999},
            format='json',
        )
        self.assertEqual(res_bad.status_code, 400)

        # 3. Branch to v2 preserves stimulus
        branch_res = self.client.post(
            f'/api/questions/{question.id}/versions/',
            data={'revision_reason': 'Cabang soal wacana'},
            format='json',
        )
        self.assertEqual(branch_res.status_code, 201)
        v2 = QuestionVersion.objects.get(pk=branch_res.data['id'])
        self.assertEqual(v2.stimulus_id, stimulus_2.id)
        self.assertEqual(branch_res.data['stimulus'], stimulus_2.id)

    def test_numerical_expected_answer_and_tolerance_preserved_on_update_and_branch(self):
        question, v1 = self._create_question_with_version(
            question_text='Berapakah kapasitas PLTS tahun 2027?',
            question_type=Question.QuestionType.NUMERICAL,
            expected_answer_text='210',
            numerical_tolerance=Decimal('0.01000'),
        )

        # 1. Update expected_answer_text and numerical_tolerance
        res_patch = self.client.patch(
            f'/api/questions/versions/{v1.id}/',
            data={
                'expected_answer_text': '240',
                'numerical_tolerance': '0.05000',
            },
            format='json',
        )
        self.assertEqual(res_patch.status_code, 200)
        v1.refresh_from_db()
        self.assertEqual(v1.expected_answer_text, '240')
        self.assertEqual(v1.numerical_tolerance, Decimal('0.05000'))
        self.assertEqual(res_patch.data['expected_answer_text'], '240')
        self.assertEqual(res_patch.data['numerical_tolerance'], '0.05000')

        # 2. Branch to v2 preserves numerical fields
        branch_res = self.client.post(
            f'/api/questions/{question.id}/versions/',
            data={'revision_reason': 'Cabang soal numerik'},
            format='json',
        )
        self.assertEqual(branch_res.status_code, 201)
        v2 = QuestionVersion.objects.get(pk=branch_res.data['id'])
        self.assertEqual(v2.expected_answer_text, '240')
        self.assertEqual(v2.numerical_tolerance, Decimal('0.05000'))
        self.assertEqual(branch_res.data['expected_answer_text'], '240')
        self.assertEqual(branch_res.data['numerical_tolerance'], '0.05000')

    def test_legacy_patch_payload_without_new_fields_does_not_overwrite_existing_data(self):
        stimulus = QuestionStimulus.objects.create(
            title='Wacana Tetap',
            content='Konten wacana yang tidak boleh hilang.',
            created_by=self.author,
        )
        _question, v1 = self._create_question_with_version(
            question_text='Soal lengkap awal',
            question_type=Question.QuestionType.NUMERICAL,
            media_url='https://cdn.giras.id/media/tetap.webp',
            stimulus=stimulus,
            expected_answer_text='42',
            numerical_tolerance=Decimal('0.02000'),
        )

        # Legacy payload: only question_text & explanation (omits all new fields)
        res = self.client.patch(
            f'/api/questions/versions/{v1.id}/',
            data={
                'question_text': 'Soal lengkap setelah edit teks saja',
                'explanation': 'Pembahasan baru',
            },
            format='json',
        )
        self.assertEqual(res.status_code, 200)
        v1.refresh_from_db()
        self.assertEqual(v1.question_text, 'Soal lengkap setelah edit teks saja')
        self.assertEqual(v1.explanation, 'Pembahasan baru')
        # None of the omitted fields may be overwritten with null/empty
        self.assertEqual(v1.media_url, 'https://cdn.giras.id/media/tetap.webp')
        self.assertEqual(v1.stimulus_id, stimulus.id)
        self.assertEqual(v1.expected_answer_text, '42')
        self.assertEqual(v1.numerical_tolerance, Decimal('0.02000'))
        # Existing response keys remain intact
        for legacy_key in (
            'id',
            'question',
            'version_number',
            'workflow_status',
            'question_text',
            'explanation',
            'question_type',
            'options',
            'reviews',
            'status_history',
        ):
            self.assertIn(legacy_key, res.data)

    def test_manual_tkp_create_accepts_decimal_option_score_and_rejects_non_finite(self):
        # POST /api/questions/ passes Decimal from DRF DecimalField -> now accepted natively
        res = self.client.post(
            '/api/questions/',
            data={
                'question_text': 'Bagaimana sikap Anda menghadapi keluhan pelanggan?',
                'question_type': 'SINGLE_CHOICE',
                'difficulty': 'MEDIUM',
                'options': [
                    {'option_text': 'Mendengarkan dan memberi solusi cepat', 'is_correct': True, 'option_score': '5.000'},
                    {'option_text': 'Mendengarkan dengan baik', 'is_correct': False, 'option_score': '4.000'},
                    {'option_text': 'Mencatat keluhan', 'is_correct': False, 'option_score': '3.000'},
                    {'option_text': 'Mengarahkan ke loket lain', 'is_correct': False, 'option_score': '2.000'},
                    {'option_text': 'Mengabaikan', 'is_correct': False, 'option_score': '1.000'},
                ],
            },
            format='json',
        )
        self.assertEqual(res.status_code, 201)
        self.assertTrue(res.data['question_code'].startswith('Q-'))
        ver = QuestionVersion.objects.get(pk=res.data['id'])
        self.assertEqual(
            list(ver.options.order_by('order').values_list('option_score', flat=True)),
            [Decimal('5.000'), Decimal('4.000'), Decimal('3.000'), Decimal('2.000'), Decimal('1.000')],
        )

        # NaN and bool option_score still rejected cleanly
        with self.assertRaises(AIGenerationValidationError):
            normalize_question_payload({
                'question_text': 'Tes NaN',
                'question_type': 'SINGLE_CHOICE',
                'options': [
                    {'option_text': 'A', 'is_correct': True, 'option_score': Decimal('NaN')},
                    {'option_text': 'B', 'is_correct': False, 'option_score': Decimal('1')},
                ],
            })
        with self.assertRaises(AIGenerationValidationError):
            normalize_question_payload({
                'question_text': 'Tes bool',
                'question_type': 'SINGLE_CHOICE',
                'options': [
                    {'option_text': 'A', 'is_correct': True, 'option_score': True},
                    {'option_text': 'B', 'is_correct': False, 'option_score': 1},
                ],
            })

    def test_full_section_5_1_metadata_authoring_branching_and_status_aliases(self):
        source = QuestionSource.objects.create(
            source_type=QuestionSource.SourceType.INTERNAL,
            name='Tim Akademik GIRAS 2026',
            rights_owner='PT GIRAS Edukasi',
            license_type='ORIGINAL_INTERNAL',
        )
        comp = Competency.objects.create(code='COMP-51', name='Penalaran Kuantitatif')
        obj = LearningObjective.objects.create(code='LO-51', name='Menyelesaikan persamaan linear')
        ind = LearningIndicator.objects.create(objective=obj, code='IND-51', name='Menghitung nilai variabel')
        tag = Tag.objects.create(name='Kisi-kisi 2026', slug='kisi-kisi-2026')

        create_res = self.client.post(
            '/api/questions/',
            data={
                'code': 'MAT-2026-001',
                'question_text': 'Tentukan nilai x jika 4x = 20.',
                'question_type': 'SINGLE_CHOICE',
                'difficulty': 'EASY',
                'estimated_time_seconds': 90,
                'valid_until': '2027-12-31',
                'source_id': source.id,
                'competency_ids': [comp.id],
                'learning_objective_ids': [obj.id],
                'learning_indicator_ids': [ind.id],
                'tag_ids': [tag.id],
                'options': [
                    {'option_text': '4', 'is_correct': False},
                    {'option_text': '5', 'is_correct': True},
                ],
            },
            format='json',
        )
        self.assertEqual(create_res.status_code, 201)
        self.assertEqual(create_res.data['question_code'], 'MAT-2026-001')
        self.assertEqual(create_res.data['canonical_status'], 'draft')
        self.assertEqual(create_res.data['estimated_time_seconds'], 90)
        self.assertEqual(create_res.data['valid_until'], '2027-12-31')
        self.assertEqual(create_res.data['source'], source.id)
        self.assertEqual(create_res.data['competencies'], [comp.id])
        self.assertEqual(create_res.data['learning_objectives'], [obj.id])
        self.assertEqual(create_res.data['learning_indicators'], [ind.id])
        self.assertEqual(create_res.data['tags'], [tag.id])

        # Duplicate question code must be rejected with 400
        dup_res = self.client.post(
            '/api/questions/',
            data={
                'code': 'mat-2026-001',
                'question_text': 'Soal duplikat kode',
                'question_type': 'SINGLE_CHOICE',
                'options': [
                    {'option_text': 'A', 'is_correct': True},
                    {'option_text': 'B', 'is_correct': False},
                ],
            },
            format='json',
        )
        self.assertEqual(dup_res.status_code, 400)

        # Legacy PATCH omitting metadata preserves estimated_time_seconds, valid_until & M2M
        v1_id = create_res.data['id']
        patch_res = self.client.patch(
            f'/api/questions/versions/{v1_id}/',
            data={'explanation': '20 dibagi 4 = 5.'},
            format='json',
        )
        self.assertEqual(patch_res.status_code, 200)
        self.assertEqual(patch_res.data['estimated_time_seconds'], 90)
        self.assertEqual(patch_res.data['valid_until'], '2027-12-31')
        self.assertEqual(patch_res.data['competencies'], [comp.id])

        # Branch v2 preserves estimated_time_seconds, valid_until, source & M2M
        v2_res = self.client.post(
            f"/api/questions/{create_res.data['question']}/versions/",
            data={'revision_reason': 'Cabang metadata lengkap'},
            format='json',
        )
        self.assertEqual(v2_res.status_code, 201)
        self.assertEqual(v2_res.data['estimated_time_seconds'], 90)
        self.assertEqual(v2_res.data['valid_until'], '2027-12-31')
        self.assertEqual(v2_res.data['source'], source.id)
        self.assertEqual(v2_res.data['competencies'], [comp.id])

        # Submit v1 for review -> canonical_status == 'review' and alias filter works
        self.client.post(f'/api/questions/versions/{v1_id}/submit-review/', format='json')
        review_list = self.client.get('/api/questions/versions/?workflow_status=review&search=MAT-2026-001')
        self.assertEqual(review_list.status_code, 200)
        self.assertEqual(review_list.data['count'], 1)
        self.assertEqual(review_list.data['results'][0]['canonical_status'], 'review')
        self.assertEqual(review_list.data['results'][0]['workflow_status'], QuestionVersion.WorkflowStatus.PENDING_REVIEW)

        # Retire v1 -> canonical_status == 'archived' and alias filter works
        reviewer = User.objects.create_user(username='rev_alias', password='password123')
        assign_role(reviewer, ROLE_REVIEWER)
        rev_client = APIClient()
        rev_client.force_authenticate(user=reviewer)
        rev_client.post(f'/api/questions/versions/{v1_id}/retire/', format='json')
        archived_list = rev_client.get('/api/questions/versions/?workflow_status=archived')
        self.assertEqual(archived_list.status_code, 200)
        self.assertTrue(
            any(row['id'] == v1_id and row['canonical_status'] == 'archived' for row in archived_list.data['results'])
        )
