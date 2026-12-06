from django.utils import timezone
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from exams.models import AssessmentItemSnapshot, AssessmentOptionSnapshot

from .models import (
    AssessmentAnalysisRun,
    Attempt,
    AttemptResponse,
    AttemptScore,
    DistractorStatistic,
    ItemStatistic,
    ReliabilityStatistic,
)


class StartAttemptInputSerializer(serializers.Serializer):
    participant_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)


class AttemptSerializer(serializers.ModelSerializer):
    remaining_seconds = serializers.SerializerMethodField()

    class Meta:
        model = Attempt
        fields = [
            'id',
            'exam',
            'assessment_revision',
            'participant_id',
            'status',
            'started_at',
            'expires_at',
            'finished_at',
            'remaining_seconds',
        ]
        read_only_fields = fields

    def get_remaining_seconds(self, obj: Attempt) -> int | None:
        if obj.expires_at is None:
            return None
        if obj.status != Attempt.Status.IN_PROGRESS:
            return 0
        delta = (obj.expires_at - timezone.now()).total_seconds()
        return max(0, int(delta))


class AttemptOptionSnapshotSerializer(serializers.ModelSerializer):
    option_text = serializers.CharField(source='option_text_snapshot', read_only=True)
    order = serializers.IntegerField(source='option_order', read_only=True)

    class Meta:
        model = AssessmentOptionSnapshot
        fields = [
            'id',
            'option_text',
            'order',
        ]


class AttemptQuestionSnapshotSerializer(serializers.ModelSerializer):
    question_text = serializers.CharField(source='question_text_snapshot', read_only=True)
    question_type = serializers.CharField(source='question_type_snapshot', read_only=True)
    order = serializers.IntegerField(source='question_order', read_only=True)
    options = AttemptOptionSnapshotSerializer(many=True, read_only=True)
    saved_response = serializers.SerializerMethodField()

    class Meta:
        model = AssessmentItemSnapshot
        fields = [
            'id',
            'question_text',
            'question_type',
            'order',
            'weight',
            'options',
            'saved_response',
        ]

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
    answer_text = serializers.CharField(required=False, allow_blank=True, default='')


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


class AttemptScoreSerializer(serializers.ModelSerializer):
    class Meta:
        model = AttemptScore
        fields = [
            'total_score',
            'max_score',
            'percentage',
            'calculation_version',
            'calculated_at',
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
