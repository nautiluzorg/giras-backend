from rest_framework import serializers

from exams.models import AssessmentItemSnapshot, AssessmentOptionSnapshot

from .models import (
    AIGenerationCandidate,
    AIGenerationRun,
    Question,
    QuestionReview,
    QuestionStatusHistory,
    QuestionVersion,
    QuestionVersionOption,
)
from .services.providers.prompts import (
    DEFAULT_PROMPT_TEMPLATE_VERSION,
    MAX_ADDITIONAL_INSTRUCTION_LENGTH,
    SYSTEM_PROMPTS,
)


class SnapshotOptionSerializer(serializers.ModelSerializer):
    option_text = serializers.CharField(source='option_text_snapshot', read_only=True)
    order = serializers.IntegerField(source='option_order', read_only=True)

    class Meta:
        model = AssessmentOptionSnapshot
        fields = [
            'id',
            'option_text',
            'order',
        ]


class SnapshotQuestionSerializer(serializers.ModelSerializer):
    question_text = serializers.CharField(source='question_text_snapshot', read_only=True)
    question_type = serializers.CharField(source='question_type_snapshot', read_only=True)
    order = serializers.IntegerField(source='question_order', read_only=True)
    options = SnapshotOptionSerializer(many=True, read_only=True)

    class Meta:
        model = AssessmentItemSnapshot
        fields = [
            'id',
            'question_text',
            'question_type',
            'order',
            'weight',
            'options',
        ]


class AIGenerationRequestSerializer(serializers.Serializer):
    subject = serializers.CharField(max_length=150)
    topic = serializers.CharField(max_length=150)
    quantity = serializers.IntegerField(min_value=1, max_value=20, default=3)
    question_type = serializers.ChoiceField(
        choices=Question.QuestionType.choices,
        default=Question.QuestionType.SINGLE_CHOICE,
    )
    difficulty = serializers.ChoiceField(
        choices=Question.Difficulty.choices,
        default=Question.Difficulty.MEDIUM,
    )
    language = serializers.CharField(max_length=10, default='id')
    competency = serializers.CharField(max_length=250, required=False, allow_blank=True, default='')
    learning_objective = serializers.CharField(
        max_length=250,
        required=False,
        allow_blank=True,
        default='',
    )
    additional_instruction = serializers.CharField(
        max_length=MAX_ADDITIONAL_INSTRUCTION_LENGTH,
        required=False,
        allow_blank=True,
        default='',
    )
    prompt_template_version = serializers.ChoiceField(
        choices=[(key, key) for key in SYSTEM_PROMPTS.keys()],
        default=DEFAULT_PROMPT_TEMPLATE_VERSION,
    )
    auto_import = serializers.BooleanField(default=True)

    category_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    subject_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    topic_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    subtopic_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    cognitive_level_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    knowledge_dimension_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    question_bank_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)


class AIGenerationCandidateSerializer(serializers.ModelSerializer):
    class Meta:
        model = AIGenerationCandidate
        fields = [
            'id',
            'candidate_number',
            'status',
            'normalized_payload',
            'validation_errors',
            'question_version',
            'imported_at',
            'created_at',
        ]
        read_only_fields = fields


class AIGenerationRunSerializer(serializers.ModelSerializer):
    candidates = AIGenerationCandidateSerializer(many=True, read_only=True)

    class Meta:
        model = AIGenerationRun
        fields = [
            'id',
            'provider',
            'model_name',
            'prompt_template_version',
            'input_context',
            'status',
            'candidate_count',
            'error_message',
            'created_at',
            'completed_at',
            'candidates',
        ]
        read_only_fields = fields


class QuestionVersionOptionSerializer(serializers.ModelSerializer):
    class Meta:
        model = QuestionVersionOption
        fields = [
            'id',
            'option_text',
            'order',
            'is_correct',
        ]
        read_only_fields = fields


class QuestionReviewSerializer(serializers.ModelSerializer):
    class Meta:
        model = QuestionReview
        fields = [
            'id',
            'version',
            'reviewer',
            'decision',
            'comments',
            'content_accuracy_score',
            'answer_key_accuracy_score',
            'academic_relevance_score',
            'language_clarity_score',
            'ambiguity_score',
            'difficulty_appropriateness_score',
            'reference_verified',
            'reviewed_at',
        ]
        read_only_fields = fields


class QuestionStatusHistorySerializer(serializers.ModelSerializer):
    class Meta:
        model = QuestionStatusHistory
        fields = [
            'id',
            'from_status',
            'to_status',
            'changed_by',
            'comment',
            'changed_at',
        ]
        read_only_fields = fields


class QuestionVersionListSerializer(serializers.ModelSerializer):
    option_count = serializers.SerializerMethodField()

    class Meta:
        model = QuestionVersion
        fields = [
            'id',
            'question',
            'version_number',
            'workflow_status',
            'question_text',
            'question_type',
            'difficulty',
            'language',
            'is_ai_generated',
            'subject',
            'topic',
            'option_count',
            'created_at',
            'approved_at',
            'published_at',
        ]
        read_only_fields = fields

    def get_option_count(self, obj):
        return obj.options.count()


class QuestionVersionDetailSerializer(serializers.ModelSerializer):
    options = QuestionVersionOptionSerializer(many=True, read_only=True)
    reviews = QuestionReviewSerializer(many=True, read_only=True)
    status_history = QuestionStatusHistorySerializer(many=True, read_only=True)

    class Meta:
        model = QuestionVersion
        fields = [
            'id',
            'question',
            'version_number',
            'workflow_status',
            'question_text',
            'explanation',
            'question_type',
            'difficulty',
            'language',
            'revision_reason',
            'is_ai_generated',
            'category',
            'subject',
            'topic',
            'subtopic',
            'cognitive_level',
            'knowledge_dimension',
            'source',
            'author',
            'created_at',
            'updated_at',
            'approved_at',
            'published_at',
            'options',
            'reviews',
            'status_history',
        ]
        read_only_fields = fields


class WorkflowCommentInputSerializer(serializers.Serializer):
    comment = serializers.CharField(required=False, allow_blank=True, default='')


class QuestionReviewInputSerializer(serializers.Serializer):
    decision = serializers.ChoiceField(choices=QuestionReview.Decision.choices)
    comments = serializers.CharField(required=False, allow_blank=True, default='')
    reviewer_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    content_accuracy_score = serializers.IntegerField(
        min_value=1, max_value=5, required=False, allow_null=True,
    )
    answer_key_accuracy_score = serializers.IntegerField(
        min_value=1, max_value=5, required=False, allow_null=True,
    )
    academic_relevance_score = serializers.IntegerField(
        min_value=1, max_value=5, required=False, allow_null=True,
    )
    language_clarity_score = serializers.IntegerField(
        min_value=1, max_value=5, required=False, allow_null=True,
    )
    ambiguity_score = serializers.IntegerField(
        min_value=1, max_value=5, required=False, allow_null=True,
    )
    difficulty_appropriateness_score = serializers.IntegerField(
        min_value=1, max_value=5, required=False, allow_null=True,
    )
    reference_verified = serializers.BooleanField(required=False, default=False)
