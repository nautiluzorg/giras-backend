from rest_framework import serializers

from .models import AssessmentRevision, Exam


class ExamSerializer(serializers.ModelSerializer):
    class Meta:
        model = Exam
        fields = [
            'id',
            'title',
            'duration',
            'is_active',
        ]


class PublishRevisionItemInputSerializer(serializers.Serializer):
    question_version_id = serializers.IntegerField(min_value=1)
    weight = serializers.DecimalField(
        max_digits=8,
        decimal_places=3,
        required=False,
        default='1',
    )
    scoring_rule = serializers.CharField(max_length=50, required=False, allow_blank=False)


class PublishAssessmentRevisionInputSerializer(serializers.Serializer):
    items = PublishRevisionItemInputSerializer(many=True, required=False)
    retire_previous = serializers.BooleanField(required=False, default=True)


class CreateAssessmentRevisionInputSerializer(serializers.Serializer):
    blueprint_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    seed = serializers.IntegerField(required=False, allow_null=True)


class AssessmentRevisionSerializer(serializers.ModelSerializer):
    item_count = serializers.SerializerMethodField()

    class Meta:
        model = AssessmentRevision
        fields = [
            'id',
            'exam',
            'blueprint',
            'revision_number',
            'status',
            'item_count',
            'created_at',
            'published_at',
        ]
        read_only_fields = fields

    def get_item_count(self, obj) -> int:
        return obj.items.count()
