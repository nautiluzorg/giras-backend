from rest_framework import serializers

from .models import AssessmentRevision, AssessmentSectionSnapshot, Exam


class ExamSerializer(serializers.ModelSerializer):
    category_code = serializers.CharField(source='category.code', read_only=True, default=None)
    category_name = serializers.CharField(source='category.name', read_only=True, default=None)

    class Meta:
        model = Exam
        fields = [
            'id',
            'title',
            'description',
            'category',
            'category_code',
            'category_name',
            'duration',
            'is_active',
            'available_from',
            'available_until',
            'max_attempts',
            'passing_score',
            'shuffle_questions',
            'shuffle_options',
            'show_result_immediately',
            'show_explanation',
            'is_free',
            'require_fullscreen',
            'disable_copy_paste',
            'max_violations',
            'auto_submit_on_violation',
        ]


class PublishRevisionSectionInputSerializer(serializers.Serializer):
    code = serializers.CharField(max_length=50)
    name = serializers.CharField(max_length=200)
    duration_minutes = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    passing_score = serializers.DecimalField(
        max_digits=10,
        decimal_places=3,
        required=False,
        allow_null=True,
    )
    scoring_method = serializers.ChoiceField(
        choices=AssessmentSectionSnapshot.ScoringMethod.choices,
        required=False,
        default=AssessmentSectionSnapshot.ScoringMethod.STANDARD,
    )


class PublishRevisionItemInputSerializer(serializers.Serializer):
    question_version_id = serializers.IntegerField(min_value=1)
    weight = serializers.DecimalField(
        max_digits=8,
        decimal_places=3,
        required=False,
        default='1',
    )
    scoring_rule = serializers.CharField(max_length=50, required=False, allow_blank=False)
    section_code = serializers.CharField(max_length=50, required=False, allow_blank=True)


class PublishAssessmentRevisionInputSerializer(serializers.Serializer):
    sections = PublishRevisionSectionInputSerializer(many=True, required=False)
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


class ExamLeaderboardEntrySerializer(serializers.Serializer):
    rank = serializers.IntegerField()
    attempt_id = serializers.IntegerField()
    participant_id = serializers.IntegerField(allow_null=True)
    username = serializers.CharField()
    total_score = serializers.DecimalField(max_digits=10, decimal_places=3)
    max_score = serializers.DecimalField(max_digits=10, decimal_places=3)
    percentage = serializers.DecimalField(max_digits=7, decimal_places=3)
    is_passed = serializers.BooleanField(allow_null=True)
    finished_at = serializers.DateTimeField(allow_null=True)
