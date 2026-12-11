from django.utils import timezone
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from exams.models import (
    AssessmentItemSnapshot,
    AssessmentOptionSnapshot,
    AssessmentSectionSnapshot,
    AssessmentStimulusSnapshot,
)

from .models import (
    AssessmentAnalysisRun,
    Attempt,
    AttemptProctoringEvent,
    AttemptResponse,
    AttemptScore,
    AttemptSectionScore,
    DistractorStatistic,
    ItemStatistic,
    ReliabilityStatistic,
)


class StartAttemptInputSerializer(serializers.Serializer):
    participant_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    access_token = serializers.CharField(
        max_length=64,
        required=False,
        allow_blank=True,
        default='',
    )
    session_id = serializers.IntegerField(min_value=1, required=False, allow_null=True, default=None)
    resume_if_active = serializers.BooleanField(required=False, default=False)


class AttemptScoreSerializer(serializers.ModelSerializer):
    class Meta:
        model = AttemptScore
        fields = [
            'total_score',
            'max_score',
            'percentage',
            'is_passed',
            'scaled_score',
            'calculation_version',
            'calculated_at',
        ]
        read_only_fields = fields


class AttemptSectionScoreSerializer(serializers.ModelSerializer):
    section_code = serializers.CharField(source='section.code', read_only=True)
    section_name = serializers.CharField(source='section.name', read_only=True)
    section_order = serializers.IntegerField(source='section.section_order', read_only=True)

    class Meta:
        model = AttemptSectionScore
        fields = [
            'section',
            'section_code',
            'section_name',
            'section_order',
            'total_score',
            'max_score',
            'percentage',
            'passing_score',
            'is_passed',
        ]
        read_only_fields = fields


class AttemptSerializer(serializers.ModelSerializer):
    remaining_seconds = serializers.SerializerMethodField()

    class Meta:
        model = Attempt
        fields = [
            'id',
            'exam',
            'assessment_revision',
            'exam_session',
            'organization',
            'class_group',
            'participant_id',
            'status',
            'started_at',
            'expires_at',
            'finished_at',
            'last_activity_at',
            'extra_time_minutes',
            'remaining_seconds',
            'violation_count',
        ]
        read_only_fields = fields

    def get_remaining_seconds(self, obj: Attempt) -> int | None:
        if obj.expires_at is None:
            return None
        if obj.status != Attempt.Status.IN_PROGRESS:
            return 0
        delta = (obj.expires_at - timezone.now()).total_seconds()
        return max(0, int(delta))


class MyAttemptHistorySerializer(serializers.ModelSerializer):
    exam_title = serializers.CharField(source='exam.title', read_only=True)
    category_code = serializers.CharField(source='exam.category.code', read_only=True, default=None)
    score = serializers.SerializerMethodField()

    class Meta:
        model = Attempt
        fields = [
            'id',
            'exam',
            'exam_title',
            'category_code',
            'assessment_revision',
            'status',
            'started_at',
            'expires_at',
            'finished_at',
            'violation_count',
            'score',
        ]
        read_only_fields = fields

    @extend_schema_field(AttemptScoreSerializer)
    def get_score(self, obj: Attempt) -> dict | None:
        try:
            summary = obj.score_summary
        except AttemptScore.DoesNotExist:
            return None
        return AttemptScoreSerializer(summary).data


class AttemptSectionInfoSerializer(serializers.ModelSerializer):
    class Meta:
        model = AssessmentSectionSnapshot
        fields = [
            'id',
            'code',
            'name',
            'section_order',
            'duration_minutes',
            'passing_score',
            'scoring_method',
            'penalty_per_wrong',
        ]


class AttemptStimulusInfoSerializer(serializers.ModelSerializer):
    title = serializers.CharField(source='title_snapshot', read_only=True)
    content = serializers.CharField(source='content_snapshot', read_only=True)
    media_url = serializers.CharField(source='media_url_snapshot', read_only=True)

    class Meta:
        model = AssessmentStimulusSnapshot
        fields = [
            'id',
            'title',
            'content',
            'media_url',
        ]


class AttemptOptionSnapshotSerializer(serializers.ModelSerializer):
    option_text = serializers.CharField(source='option_text_snapshot', read_only=True)
    media_url = serializers.CharField(source='media_url_snapshot', read_only=True)
    order = serializers.IntegerField(source='option_order', read_only=True)

    class Meta:
        model = AssessmentOptionSnapshot
        fields = [
            'id',
            'option_text',
            'media_url',
            'order',
        ]


class AttemptQuestionSnapshotSerializer(serializers.ModelSerializer):
    question_text = serializers.CharField(source='question_text_snapshot', read_only=True)
    media_url = serializers.CharField(source='media_url_snapshot', read_only=True)
    question_type = serializers.CharField(source='question_type_snapshot', read_only=True)
    order = serializers.SerializerMethodField()
    section = AttemptSectionInfoSerializer(read_only=True)
    stimulus = AttemptStimulusInfoSerializer(read_only=True)
    options = serializers.SerializerMethodField()
    saved_response = serializers.SerializerMethodField()

    class Meta:
        model = AssessmentItemSnapshot
        fields = [
            'id',
            'question_text',
            'media_url',
            'question_type',
            'order',
            'weight',
            'section',
            'stimulus',
            'options',
            'saved_response',
        ]

    def get_order(self, obj: AssessmentItemSnapshot) -> int:
        order_map = self.context.get('display_order_by_item', {})
        return order_map.get(obj.id, obj.question_order)

    @extend_schema_field(AttemptOptionSnapshotSerializer(many=True))
    def get_options(self, obj: AssessmentItemSnapshot) -> list[dict]:
        option_order_map = self.context.get('option_order_by_item', {})
        all_options = list(obj.options.all())
        custom_ids = option_order_map.get(obj.id)
        if custom_ids:
            by_id = {opt.id: opt for opt in all_options}
            ordered = [by_id[oid] for oid in custom_ids if oid in by_id]
            for opt in all_options:
                if opt.id not in custom_ids:
                    ordered.append(opt)
            serialized = []
            for idx, opt in enumerate(ordered, start=1):
                serialized.append({
                    'id': opt.id,
                    'option_text': opt.option_text_snapshot,
                    'media_url': opt.media_url_snapshot,
                    'order': idx,
                })
            return serialized

        return AttemptOptionSnapshotSerializer(all_options, many=True).data

    @extend_schema_field(dict)
    def get_saved_response(self, obj: AssessmentItemSnapshot) -> dict | None:
        responses_by_item = self.context.get('responses_by_item', {})
        response = responses_by_item.get(obj.id)
        if response is None:
            return None
        return {
            'id': response.id,
            'selected_option_id': response.selected_option_id,
            'selected_option_ids': [opt.id for opt in response.selected_options.all()],
            'answer_text': response.answer_text,
            'is_marked_for_review': response.is_marked_for_review,
            'answered_at': response.answered_at,
        }


class SaveAttemptResponseInputSerializer(serializers.Serializer):
    item_id = serializers.IntegerField(min_value=1)
    selected_option_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    selected_option_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        required=False,
        allow_null=True,
    )
    answer_text = serializers.CharField(required=False, allow_blank=True)
    is_marked_for_review = serializers.BooleanField(required=False)


class AttemptResponseSavedSerializer(serializers.ModelSerializer):
    selected_option_ids = serializers.SerializerMethodField()

    class Meta:
        model = AttemptResponse
        fields = [
            'id',
            'attempt',
            'item',
            'selected_option',
            'selected_option_ids',
            'answer_text',
            'is_marked_for_review',
            'answered_at',
        ]
        read_only_fields = fields

    def get_selected_option_ids(self, obj: AttemptResponse) -> list[int]:
        return list(obj.selected_options.values_list('id', flat=True))


class ManualGradeInputSerializer(serializers.Serializer):
    score = serializers.DecimalField(max_digits=10, decimal_places=3, min_value=0)
    is_correct = serializers.BooleanField(required=False, allow_null=True, default=None)
    grading_notes = serializers.CharField(required=False, allow_blank=True, default='')


class GradedAttemptResponseSerializer(serializers.ModelSerializer):
    class Meta:
        model = AttemptResponse
        fields = [
            'id',
            'attempt',
            'item',
            'answer_text',
            'is_correct',
            'score',
            'graded_by',
            'graded_at',
            'grading_notes',
        ]
        read_only_fields = fields


class CreateAnalysisRunInputSerializer(serializers.Serializer):
    attempt_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        required=False,
    )
    async_mode = serializers.BooleanField(required=False, allow_null=True, default=None)


class ItemStatisticSerializer(serializers.ModelSerializer):
    question_order = serializers.IntegerField(source='item.question_order', read_only=True)

    class Meta:
        model = ItemStatistic
        fields = [
            'id',
            'item',
            'question_order',
            'valid_responses',
            'correct_responses',
            'incorrect_responses',
            'omitted_responses',
            'facility_index',
            'discrimination_index',
            'point_biserial',
            'item_total_correlation',
            'calculated_at',
        ]
        read_only_fields = fields


class DistractorStatisticSerializer(serializers.ModelSerializer):
    item_id = serializers.IntegerField(source='option.item_id', read_only=True)
    option_order = serializers.IntegerField(source='option.option_order', read_only=True)
    is_correct_snapshot = serializers.BooleanField(
        source='option.is_correct_snapshot',
        read_only=True,
    )

    class Meta:
        model = DistractorStatistic
        fields = [
            'id',
            'item_id',
            'option',
            'option_order',
            'is_correct_snapshot',
            'selection_count',
            'selection_rate',
            'is_effective',
            'calculated_at',
        ]
        read_only_fields = fields


class ReliabilityStatisticSerializer(serializers.ModelSerializer):
    class Meta:
        model = ReliabilityStatistic
        fields = [
            'method',
            'coefficient',
            'item_count',
            'response_count',
            'calculated_at',
        ]
        read_only_fields = fields


class AssessmentAnalysisRunSerializer(serializers.ModelSerializer):
    item_statistics = ItemStatisticSerializer(many=True, read_only=True)
    distractor_statistics = DistractorStatisticSerializer(many=True, read_only=True)
    reliability = ReliabilityStatisticSerializer(read_only=True)

    class Meta:
        model = AssessmentAnalysisRun
        fields = [
            'id',
            'revision',
            'status',
            'sample_size',
            'methodology',
            'created_by',
            'created_at',
            'completed_at',
            'error_message',
            'reliability',
            'item_statistics',
            'distractor_statistics',
        ]
        read_only_fields = fields


class ProctoringEventInputSerializer(serializers.Serializer):
    event_type = serializers.ChoiceField(choices=AttemptProctoringEvent.EventType.choices)
    client_session_id = serializers.CharField(max_length=80, required=False, allow_blank=True, default='')
    metadata = serializers.DictField(required=False, default=dict)


class AttemptProctoringEventSerializer(serializers.ModelSerializer):
    class Meta:
        model = AttemptProctoringEvent
        fields = [
            'id',
            'event_type',
            'is_violation',
            'client_session_id',
            'ip_address',
            'metadata',
            'occurred_at',
        ]
        read_only_fields = fields


class ProctoringEventRecordResponseSerializer(serializers.Serializer):
    event = AttemptProctoringEventSerializer(allow_null=True)
    violation_count = serializers.IntegerField()
    max_violations = serializers.IntegerField()
    auto_submitted = serializers.BooleanField()
    attempt_status = serializers.CharField()
    session_conflict = serializers.BooleanField()


class ExamProctoringSummaryItemSerializer(serializers.Serializer):
    attempt_id = serializers.IntegerField()
    participant_id = serializers.IntegerField(allow_null=True)
    username = serializers.CharField()
    full_name = serializers.CharField()
    institution_name = serializers.CharField()
    status = serializers.CharField()
    violation_count = serializers.IntegerField()
    event_breakdown = serializers.DictField(child=serializers.IntegerField())
    percentage = serializers.CharField(allow_null=True)
    last_event_at = serializers.DateTimeField(allow_null=True)
    started_at = serializers.DateTimeField()
    finished_at = serializers.DateTimeField(allow_null=True)
