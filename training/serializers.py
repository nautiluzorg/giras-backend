"""Serializers for TrainingProgram, TrainingModule, TrainingEnrollment & MyTrainings (Task 3.4)."""

from decimal import Decimal

from rest_framework import serializers

from organizations.models import ClassGroup
from questions.models import Competency

from .models import TrainingEnrollment, TrainingModule, TrainingProgram


class TrainingProgramSerializer(serializers.ModelSerializer):
    status_label = serializers.CharField(source='get_status_display', read_only=True)
    branch_code = serializers.CharField(source='branch.code', read_only=True, default=None)
    branch_name = serializers.CharField(source='branch.name', read_only=True, default=None)
    pre_test_exam_title = serializers.CharField(
        source='pre_test_exam.title',
        read_only=True,
        default=None,
    )
    post_test_exam_title = serializers.CharField(
        source='post_test_exam.title',
        read_only=True,
        default=None,
    )
    target_competencies = serializers.PrimaryKeyRelatedField(
        many=True,
        queryset=Competency.objects.all(),
        required=False,
    )
    module_count = serializers.SerializerMethodField()
    enrollment_count = serializers.SerializerMethodField()

    class Meta:
        model = TrainingProgram
        fields = [
            'id',
            'organization',
            'branch',
            'branch_code',
            'branch_name',
            'code',
            'title',
            'description',
            'category_label',
            'level_label',
            'status',
            'status_label',
            'pre_test_exam',
            'pre_test_exam_title',
            'post_test_exam',
            'post_test_exam_title',
            'passing_percentage',
            'starts_at',
            'ends_at',
            'target_competencies',
            'module_count',
            'enrollment_count',
            'created_by',
            'created_at',
            'updated_at',
        ]
        read_only_fields = [
            'id',
            'organization',
            'branch_code',
            'branch_name',
            'status_label',
            'pre_test_exam_title',
            'post_test_exam_title',
            'module_count',
            'enrollment_count',
            'created_by',
            'created_at',
            'updated_at',
        ]

    def get_module_count(self, obj: TrainingProgram) -> int:
        annotated = getattr(obj, 'annotated_module_count', None)
        if annotated is not None:
            return annotated
        return obj.modules.count()

    def get_enrollment_count(self, obj: TrainingProgram) -> int:
        annotated = getattr(obj, 'annotated_enrollment_count', None)
        if annotated is not None:
            return annotated
        return obj.enrollments.count()

    def validate_passing_percentage(self, value: Decimal) -> Decimal:
        if value < Decimal('0') or value > Decimal('100'):
            raise serializers.ValidationError('Ambang ketuntasan harus berada di antara 0 dan 100.')
        return value

    def validate(self, attrs):
        starts_at = attrs.get('starts_at', getattr(self.instance, 'starts_at', None))
        ends_at = attrs.get('ends_at', getattr(self.instance, 'ends_at', None))
        if starts_at and ends_at and ends_at <= starts_at:
            raise serializers.ValidationError(
                {'ends_at': 'Tanggal selesai program harus lebih lambat dari tanggal mulai.'}
            )
        pre_exam = attrs.get('pre_test_exam', getattr(self.instance, 'pre_test_exam', None))
        post_exam = attrs.get('post_test_exam', getattr(self.instance, 'post_test_exam', None))
        if pre_exam is not None and post_exam is not None and pre_exam.id == post_exam.id:
            raise serializers.ValidationError(
                {'post_test_exam': 'Exam post-test harus berbeda dengan exam pre-test.'}
            )
        return attrs


class TrainingModuleSerializer(serializers.ModelSerializer):
    module_type_label = serializers.CharField(source='get_module_type_display', read_only=True)
    exam_title = serializers.CharField(source='exam.title', read_only=True, default=None)

    class Meta:
        model = TrainingModule
        fields = [
            'id',
            'program',
            'module_order',
            'title',
            'description',
            'module_type',
            'module_type_label',
            'exam',
            'exam_title',
            'min_passing_percentage',
            'is_required',
            'created_at',
            'updated_at',
        ]
        read_only_fields = [
            'id',
            'program',
            'module_type_label',
            'exam_title',
            'created_at',
            'updated_at',
        ]

    def validate_min_passing_percentage(self, value: Decimal | None) -> Decimal | None:
        if value is not None and (value < Decimal('0') or value > Decimal('100')):
            raise serializers.ValidationError('Ambang ketuntasan modul harus antara 0 dan 100.')
        return value


class TrainingExamProgressSerializer(serializers.Serializer):
    exam_id = serializers.IntegerField()
    exam_title = serializers.CharField()
    assessment_status = serializers.CharField()
    assessment_status_label = serializers.CharField()
    effective_disclaimer = serializers.CharField()
    attempt_id = serializers.IntegerField(allow_null=True)
    attempt_status = serializers.CharField(allow_null=True)
    total_score = serializers.FloatField(allow_null=True)
    max_score = serializers.FloatField(allow_null=True)
    percentage = serializers.FloatField(allow_null=True)
    meets_threshold = serializers.BooleanField(allow_null=True)
    finished_at = serializers.DateTimeField(allow_null=True)


class TrainingModuleProgressSerializer(serializers.Serializer):
    module_id = serializers.IntegerField()
    module_order = serializers.IntegerField()
    title = serializers.CharField()
    module_type = serializers.CharField()
    module_type_label = serializers.CharField()
    is_required = serializers.BooleanField()
    is_non_cbt = serializers.BooleanField()
    min_passing_percentage = serializers.FloatField(allow_null=True)
    exam = TrainingExamProgressSerializer(allow_null=True)


class TrainingEnrollmentSerializer(serializers.ModelSerializer):
    status_label = serializers.CharField(source='get_status_display', read_only=True)
    username = serializers.CharField(source='user.username', read_only=True)
    email = serializers.EmailField(source='user.email', read_only=True)
    full_name = serializers.SerializerMethodField()
    class_group_code = serializers.CharField(
        source='class_group.code',
        read_only=True,
        default=None,
    )
    class_group_name = serializers.CharField(
        source='class_group.name',
        read_only=True,
        default=None,
    )
    pre_test_percentage = serializers.SerializerMethodField()
    post_test_percentage = serializers.SerializerMethodField()
    score_delta_percentage = serializers.SerializerMethodField()
    completed_required_modules = serializers.SerializerMethodField()
    total_required_cbt_modules = serializers.SerializerMethodField()

    class Meta:
        model = TrainingEnrollment
        fields = [
            'id',
            'organization',
            'program',
            'user',
            'username',
            'email',
            'full_name',
            'class_group',
            'class_group_code',
            'class_group_name',
            'status',
            'status_label',
            'participant_level',
            'pre_test_attempt',
            'post_test_attempt',
            'pre_test_percentage',
            'post_test_percentage',
            'score_delta_percentage',
            'completed_required_modules',
            'total_required_cbt_modules',
            'notes',
            'enrolled_at',
            'completed_at',
            'updated_at',
        ]
        read_only_fields = [
            'id',
            'organization',
            'program',
            'user',
            'username',
            'email',
            'full_name',
            'class_group_code',
            'class_group_name',
            'status_label',
            'pre_test_attempt',
            'post_test_attempt',
            'pre_test_percentage',
            'post_test_percentage',
            'score_delta_percentage',
            'completed_required_modules',
            'total_required_cbt_modules',
            'enrolled_at',
            'updated_at',
        ]

    def _progress(self, obj: TrainingEnrollment) -> dict:
        progress_map = self.context.get('progress_map') or {}
        return progress_map.get(obj.id) or {}

    def get_full_name(self, obj: TrainingEnrollment) -> str:
        profile = getattr(obj.user, 'profile', None)
        if profile and profile.full_name:
            return profile.full_name
        return obj.user.get_full_name().strip() or obj.user.username

    def get_pre_test_percentage(self, obj: TrainingEnrollment) -> float | None:
        pre = self._progress(obj).get('pre_test')
        return pre['percentage'] if pre else None

    def get_post_test_percentage(self, obj: TrainingEnrollment) -> float | None:
        post = self._progress(obj).get('post_test')
        return post['percentage'] if post else None

    def get_score_delta_percentage(self, obj: TrainingEnrollment) -> float | None:
        return self._progress(obj).get('score_delta_percentage')

    def get_completed_required_modules(self, obj: TrainingEnrollment) -> int:
        return int(self._progress(obj).get('completed_required_modules', 0))

    def get_total_required_cbt_modules(self, obj: TrainingEnrollment) -> int:
        return int(self._progress(obj).get('total_required_cbt_modules', 0))


class TrainingEnrollmentCreateInputSerializer(serializers.Serializer):
    user_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        required=False,
        default=list,
    )
    class_group = serializers.PrimaryKeyRelatedField(
        queryset=ClassGroup.objects.all(),
        required=False,
        allow_null=True,
    )
    participant_level = serializers.CharField(
        max_length=80,
        required=False,
        allow_blank=True,
        default='',
    )
    notes = serializers.CharField(required=False, allow_blank=True, default='')


class TrainingEnrollmentBulkCreateResultSerializer(serializers.Serializer):
    created_count = serializers.IntegerField()
    skipped_count = serializers.IntegerField()
    enrollments = TrainingEnrollmentSerializer(many=True)


class MyTrainingItemSerializer(serializers.Serializer):
    enrollment_id = serializers.IntegerField()
    program_id = serializers.IntegerField()
    program_code = serializers.CharField()
    program_title = serializers.CharField()
    program_description = serializers.CharField()
    category_label = serializers.CharField()
    level_label = serializers.CharField()
    program_status = serializers.CharField()
    program_status_label = serializers.CharField()
    passing_percentage = serializers.FloatField()
    starts_at = serializers.DateTimeField(allow_null=True)
    ends_at = serializers.DateTimeField(allow_null=True)
    enrollment_status = serializers.CharField()
    enrollment_status_label = serializers.CharField()
    participant_level = serializers.CharField()
    enrolled_at = serializers.DateTimeField()
    completed_at = serializers.DateTimeField(allow_null=True)
    pre_test = TrainingExamProgressSerializer(allow_null=True)
    post_test = TrainingExamProgressSerializer(allow_null=True)
    score_delta_percentage = serializers.FloatField(allow_null=True)
    completed_required_modules = serializers.IntegerField()
    total_required_cbt_modules = serializers.IntegerField()
    modules = TrainingModuleProgressSerializer(many=True)
