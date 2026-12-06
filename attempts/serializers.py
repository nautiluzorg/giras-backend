from django.utils import timezone
from rest_framework import serializers

from exams.models import AssessmentItemSnapshot, AssessmentOptionSnapshot

from .models import Attempt, AttemptResponse, AttemptScore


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

    def get_saved_response(self, obj: AssessmentItemSnapshot):
        responses_by_item = self.context.get('responses_by_item', {})
        response = responses_by_item.get(obj.id)
        if response is None:
            return None
        return {
            'id': response.id,
            'selected_option_id': response.selected_option_id,
            'answer_text': response.answer_text,
            'answered_at': response.answered_at,
        }


class SaveAttemptResponseInputSerializer(serializers.Serializer):
    item_id = serializers.IntegerField(min_value=1)
    selected_option_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    answer_text = serializers.CharField(required=False, allow_blank=True, default='')


class AttemptResponseSavedSerializer(serializers.ModelSerializer):
    class Meta:
        model = AttemptResponse
        fields = [
            'id',
            'attempt',
            'item',
            'selected_option',
            'answer_text',
            'answered_at',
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
