from rest_framework import serializers

from exams.models import AssessmentItemSnapshot, AssessmentOptionSnapshot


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
