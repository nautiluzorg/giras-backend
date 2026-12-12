from django.contrib.auth import get_user_model
from rest_framework import serializers

from attempts.scaling_service import validate_scaling_config
from organizations.models import ClassGroup

from .models import AssessmentRevision, AssessmentSectionSnapshot, Exam, ExamSession

User = get_user_model()


class ExamSerializer(serializers.ModelSerializer):
    category_code = serializers.CharField(source='category.code', read_only=True, default=None)
    category_name = serializers.CharField(source='category.name', read_only=True, default=None)
    market_category_code = serializers.CharField(
        source='market_category.code',
        read_only=True,
        default=None,
    )
    market_category_name = serializers.CharField(
        source='market_category.name',
        read_only=True,
        default=None,
    )
    education_level_code = serializers.CharField(
        source='education_level.code',
        read_only=True,
        default=None,
    )
    education_level_name = serializers.CharField(
        source='education_level.name',
        read_only=True,
        default=None,
    )
    exam_type_code = serializers.CharField(
        source='exam_type.code',
        read_only=True,
        default=None,
    )
    exam_type_name = serializers.CharField(
        source='exam_type.name',
        read_only=True,
        default=None,
    )
    assessment_status_label = serializers.CharField(
        source='get_assessment_status_display',
        read_only=True,
    )
    navigation_mode_label = serializers.CharField(
        source='get_navigation_mode_display',
        read_only=True,
    )
    effective_disclaimer = serializers.CharField(
        source='get_effective_disclaimer',
        read_only=True,
    )
    access_token = serializers.CharField(
        max_length=32,
        required=False,
        allow_blank=True,
        write_only=True,
    )
    requires_token = serializers.SerializerMethodField()

    class Meta:
        model = Exam
        fields = [
            'id',
            'title',
            'description',
            'instructions',
            'organization',
            'visibility',
            'category',
            'category_code',
            'category_name',
            'market_category',
            'market_category_code',
            'market_category_name',
            'education_level',
            'education_level_code',
            'education_level_name',
            'exam_type',
            'exam_type_code',
            'exam_type_name',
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
            'access_token',
            'requires_token',
            'assessment_status',
            'assessment_status_label',
            'disclaimer_text',
            'effective_disclaimer',
            'navigation_mode',
            'navigation_mode_label',
            'scaling_config',
        ]

    def get_requires_token(self, obj: Exam) -> bool:
        return bool((obj.access_token or '').strip())

    def validate_scaling_config(self, value):
        try:
            return validate_scaling_config(value)
        except ValueError as exc:
            raise serializers.ValidationError(str(exc)) from exc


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
    penalty_per_wrong = serializers.DecimalField(
        max_digits=8,
        decimal_places=3,
        min_value=0,
        required=False,
        default='0',
    )


class PublishRevisionItemInputSerializer(serializers.Serializer):
    question_version_id = serializers.IntegerField(min_value=1)
    weight = serializers.DecimalField(
        max_digits=8,
        decimal_places=3,
        required=False,
        default='1',
    )
    penalty_per_wrong = serializers.DecimalField(
        max_digits=8,
        decimal_places=3,
        min_value=0,
        required=False,
        allow_null=True,
        default=None,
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


class ExamSessionSerializer(serializers.ModelSerializer):
    requires_token = serializers.SerializerMethodField()
    session_status_label = serializers.CharField(
        source='get_session_status_display',
        read_only=True,
    )
    session_type_label = serializers.CharField(
        source='get_session_type_display',
        read_only=True,
    )
    target_class_groups = serializers.PrimaryKeyRelatedField(
        many=True,
        queryset=ClassGroup.objects.all(),
        required=False,
    )
    eligible_users = serializers.PrimaryKeyRelatedField(
        many=True,
        queryset=User.objects.all(),
        required=False,
    )

    class Meta:
        model = ExamSession
        fields = [
            'id',
            'exam',
            'organization',
            'title',
            'code',
            'session_type',
            'session_type_label',
            'access_token',
            'requires_token',
            'starts_at',
            'ends_at',
            'allow_late_join_minutes',
            'max_participants',
            'target_class_groups',
            'eligible_users',
            'session_status',
            'session_status_label',
            'created_by',
            'created_at',
            'updated_at',
        ]
        read_only_fields = [
            'id',
            'exam',
            'organization',
            'session_type_label',
            'session_status_label',
            'created_by',
            'created_at',
            'updated_at',
        ]

    def get_requires_token(self, obj: ExamSession) -> bool:
        return bool((obj.access_token or '').strip())

    def validate(self, attrs):
        starts_at = attrs.get('starts_at', getattr(self.instance, 'starts_at', None))
        ends_at = attrs.get('ends_at', getattr(self.instance, 'ends_at', None))
        if starts_at and ends_at and ends_at <= starts_at:
            raise serializers.ValidationError(
                {'ends_at': 'Waktu berakhir sesi harus lebih besar dari waktu mulai.'}
            )
        return attrs
