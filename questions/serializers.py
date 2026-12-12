from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from exams.models import AssessmentItemSnapshot, AssessmentOptionSnapshot

from .asset_views import QuestionAssetSerializer
from .issue_serializers import ActiveRevisionUsageSerializer
from .models import (
    AIGenerationCandidate,
    AIGenerationRun,
    Question,
    QuestionReview,
    QuestionStatusHistory,
    QuestionVersion,
    QuestionVersionOption,
)
from .services.issues import OPEN_ISSUE_STATUSES, get_active_revision_usage
from .services.providers.prompts import (
    DEFAULT_PROMPT_TEMPLATE_VERSION,
    MAX_ADDITIONAL_INSTRUCTION_LENGTH,
    SYSTEM_PROMPTS,
    resolve_exam_profile_guideline,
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
    option_count = serializers.IntegerField(min_value=2, max_value=6, required=False, default=4)
    weighted_scoring = serializers.BooleanField(required=False, default=False)
    use_katex = serializers.BooleanField(required=False, default=False)
    exam_profile = serializers.CharField(
        max_length=50,
        required=False,
        allow_blank=True,
        default='',
    )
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
    async_mode = serializers.BooleanField(required=False, allow_null=True, default=None)

    category_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    subject_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    topic_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    subtopic_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    cognitive_level_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    knowledge_dimension_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    question_bank_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)

    def validate_exam_profile(self, value: str) -> str:
        normalized = (value or '').strip().upper()
        if not normalized:
            return ''
        if resolve_exam_profile_guideline(normalized) is None:
            raise serializers.ValidationError(
                f'exam_profile "{normalized}" tidak ditemukan pada konfigurasi profil ujian aktif.'
            )
        return normalized

    def validate(self, attrs):
        if attrs.get('weighted_scoring'):
            if attrs.get('question_type') != Question.QuestionType.SINGLE_CHOICE:
                raise serializers.ValidationError(
                    {'weighted_scoring': 'Skoring berbobot (TKP 1-5) hanya mendukung tipe soal SINGLE_CHOICE.'}
                )
            attrs['option_count'] = 5
        return attrs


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


class QuestionVersionOptionDimensionWeightSerializer(serializers.Serializer):
    dimension_id = serializers.IntegerField(read_only=True)
    dimension_code = serializers.CharField(source='dimension.code', read_only=True)
    dimension_name = serializers.CharField(source='dimension.name', read_only=True)
    framework_code = serializers.CharField(source='dimension.framework_code', read_only=True)
    weight = serializers.DecimalField(max_digits=8, decimal_places=3, read_only=True)


class QuestionVersionOptionSerializer(serializers.ModelSerializer):
    dimension_weights = QuestionVersionOptionDimensionWeightSerializer(many=True, read_only=True)

    class Meta:
        model = QuestionVersionOption
        fields = [
            'id',
            'option_text',
            'match_target',
            'media_url',
            'order',
            'is_correct',
            'option_score',
            'dimension_weights',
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
    question_code = serializers.CharField(source='question.code', read_only=True)
    organization = serializers.IntegerField(source='question.organization_id', read_only=True)
    visibility = serializers.CharField(source='question.visibility', read_only=True)
    canonical_status = serializers.CharField(read_only=True)
    option_count = serializers.SerializerMethodField()

    class Meta:
        model = QuestionVersion
        fields = [
            'id',
            'question',
            'question_code',
            'organization',
            'visibility',
            'version_number',
            'workflow_status',
            'canonical_status',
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

    def get_option_count(self, obj) -> int:
        return obj.options.count()


class QuestionVersionDetailSerializer(serializers.ModelSerializer):
    question_code = serializers.CharField(source='question.code', read_only=True)
    organization = serializers.IntegerField(source='question.organization_id', read_only=True)
    visibility = serializers.CharField(source='question.visibility', read_only=True)
    canonical_status = serializers.CharField(read_only=True)
    options = QuestionVersionOptionSerializer(many=True, read_only=True)
    assets = QuestionAssetSerializer(many=True, read_only=True)
    reviews = QuestionReviewSerializer(many=True, read_only=True)
    status_history = QuestionStatusHistorySerializer(many=True, read_only=True)
    open_issue_count = serializers.SerializerMethodField()
    is_used_in_active_revision = serializers.SerializerMethodField()
    active_revision_usages = serializers.SerializerMethodField()

    class Meta:
        model = QuestionVersion
        fields = [
            'id',
            'question',
            'question_code',
            'organization',
            'visibility',
            'version_number',
            'workflow_status',
            'canonical_status',
            'question_text',
            'media_url',
            'stimulus',
            'explanation',
            'expected_answer_text',
            'numerical_tolerance',
            'question_type',
            'difficulty',
            'language',
            'estimated_time_seconds',
            'valid_until',
            'revision_reason',
            'is_ai_generated',
            'category',
            'education_level',
            'subject',
            'topic',
            'subtopic',
            'cognitive_level',
            'knowledge_dimension',
            'source',
            'author',
            'competencies',
            'learning_objectives',
            'learning_indicators',
            'tags',
            'created_at',
            'updated_at',
            'approved_at',
            'published_at',
            'options',
            'assets',
            'reviews',
            'status_history',
            'open_issue_count',
            'is_used_in_active_revision',
            'active_revision_usages',
        ]
        read_only_fields = fields

    def _get_usages(self, obj) -> list[dict]:
        cache_attr = '_cached_active_revision_usages'
        cached = getattr(obj, cache_attr, None)
        if cached is None:
            cached = get_active_revision_usage(obj)
            setattr(obj, cache_attr, cached)
        return cached

    def get_open_issue_count(self, obj) -> int:
        return obj.issue_reports.filter(report_status__in=OPEN_ISSUE_STATUSES).count()

    def get_is_used_in_active_revision(self, obj) -> bool:
        return bool(self._get_usages(obj))

    @extend_schema_field(ActiveRevisionUsageSerializer(many=True))
    def get_active_revision_usages(self, obj) -> list[dict]:
        return self._get_usages(obj)


class WorkflowCommentInputSerializer(serializers.Serializer):
    comment = serializers.CharField(required=False, allow_blank=True, default='')


class OptionDimensionWeightInputSerializer(serializers.Serializer):
    dimension_id = serializers.IntegerField(min_value=1)
    weight = serializers.DecimalField(max_digits=8, decimal_places=3)


class QuestionOptionInputSerializer(serializers.Serializer):
    option_text = serializers.CharField()
    match_target = serializers.CharField(required=False, allow_blank=True, default='')
    media_url = serializers.CharField(max_length=500, required=False, allow_blank=True, default='')
    is_correct = serializers.BooleanField(default=False)
    option_score = serializers.DecimalField(
        max_digits=8,
        decimal_places=3,
        required=False,
        allow_null=True,
    )
    dimension_weights = OptionDimensionWeightInputSerializer(
        many=True,
        required=False,
        default=list,
    )


class QuestionManualCreateSerializer(serializers.Serializer):
    code = serializers.CharField(max_length=64, required=False, allow_blank=True, default='')
    question_text = serializers.CharField()
    media_url = serializers.CharField(max_length=500, required=False, allow_blank=True, default='')
    stimulus_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    expected_answer_text = serializers.CharField(required=False, allow_blank=True, default='')
    numerical_tolerance = serializers.DecimalField(
        max_digits=10,
        decimal_places=5,
        required=False,
        allow_null=True,
    )
    question_type = serializers.ChoiceField(
        choices=Question.QuestionType.choices,
        default=Question.QuestionType.SINGLE_CHOICE,
    )
    difficulty = serializers.ChoiceField(
        choices=Question.Difficulty.choices,
        required=False,
        allow_blank=True,
        default='',
    )
    language = serializers.CharField(max_length=10, required=False, default='id')
    estimated_time_seconds = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    valid_until = serializers.DateField(required=False, allow_null=True)
    explanation = serializers.CharField(required=False, allow_blank=True, default='')
    revision_reason = serializers.CharField(required=False, allow_blank=True, default='')
    options = QuestionOptionInputSerializer(many=True, required=False, default=list)
    category_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    education_level_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    subject_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    topic_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    subtopic_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    cognitive_level_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    knowledge_dimension_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    source_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    competency_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        required=False,
    )
    learning_objective_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        required=False,
    )
    learning_indicator_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        required=False,
    )
    tag_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        required=False,
    )
    question_bank_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)


class QuestionVersionUpdateSerializer(serializers.Serializer):
    question_text = serializers.CharField(required=False)
    media_url = serializers.CharField(max_length=500, required=False, allow_blank=True)
    stimulus_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    expected_answer_text = serializers.CharField(required=False, allow_blank=True)
    numerical_tolerance = serializers.DecimalField(
        max_digits=10,
        decimal_places=5,
        required=False,
        allow_null=True,
    )
    question_type = serializers.ChoiceField(
        choices=Question.QuestionType.choices,
        required=False,
    )
    difficulty = serializers.ChoiceField(
        choices=Question.Difficulty.choices,
        required=False,
        allow_blank=True,
    )
    language = serializers.CharField(max_length=10, required=False)
    estimated_time_seconds = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    valid_until = serializers.DateField(required=False, allow_null=True)
    explanation = serializers.CharField(required=False, allow_blank=True)
    revision_reason = serializers.CharField(required=False, allow_blank=True)
    options = QuestionOptionInputSerializer(many=True, required=False)
    category_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    education_level_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    subject_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    topic_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    subtopic_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    cognitive_level_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    knowledge_dimension_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    source_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    competency_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        required=False,
    )
    learning_objective_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        required=False,
    )
    learning_indicator_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        required=False,
    )
    tag_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        required=False,
    )


class CreateNewQuestionVersionInputSerializer(serializers.Serializer):
    source_version_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    revision_reason = serializers.CharField(required=False, allow_blank=True, default='')


class QuestionReviewInputSerializer(serializers.Serializer):
    decision = serializers.ChoiceField(choices=QuestionReview.Decision.choices)
    comments = serializers.CharField(required=False, allow_blank=True, default='')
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
