from rest_framework import serializers

from questions.models import Competency

from .models import CandidateApplication, JobRequisition, RecruitmentStage


class JobRequisitionSerializer(serializers.ModelSerializer):
    employment_type_label = serializers.CharField(
        source='get_employment_type_display',
        read_only=True,
    )
    status_label = serializers.CharField(source='get_status_display', read_only=True)
    branch_code = serializers.CharField(source='branch.code', read_only=True, default=None)
    branch_name = serializers.CharField(source='branch.name', read_only=True, default=None)
    target_competencies = serializers.PrimaryKeyRelatedField(
        many=True,
        queryset=Competency.objects.all(),
        required=False,
    )
    stage_count = serializers.SerializerMethodField()
    candidate_count = serializers.SerializerMethodField()
    competency_target_count = serializers.SerializerMethodField()

    class Meta:
        model = JobRequisition
        fields = [
            'id',
            'organization',
            'branch',
            'branch_code',
            'branch_name',
            'code',
            'title',
            'department',
            'description',
            'employment_type',
            'employment_type_label',
            'status',
            'status_label',
            'target_headcount',
            'opens_at',
            'closes_at',
            'target_competencies',
            'stage_count',
            'candidate_count',
            'competency_target_count',
            'created_by',
            'created_at',
            'updated_at',
        ]
        read_only_fields = [
            'id',
            'organization',
            'branch_code',
            'branch_name',
            'employment_type_label',
            'status_label',
            'stage_count',
            'candidate_count',
            'competency_target_count',
            'created_by',
            'created_at',
            'updated_at',
        ]

    def get_stage_count(self, obj: JobRequisition) -> int:
        annotated = getattr(obj, 'annotated_stage_count', None)
        if annotated is not None:
            return annotated
        return obj.stages.count()

    def get_candidate_count(self, obj: JobRequisition) -> int:
        annotated = getattr(obj, 'annotated_candidate_count', None)
        if annotated is not None:
            return annotated
        return obj.applications.count()

    def get_competency_target_count(self, obj: JobRequisition) -> int:
        annotated = getattr(obj, 'annotated_competency_target_count', None)
        if annotated is not None:
            return annotated
        return obj.competency_targets.count()

    def validate(self, attrs):
        opens_at = attrs.get('opens_at', getattr(self.instance, 'opens_at', None))
        closes_at = attrs.get('closes_at', getattr(self.instance, 'closes_at', None))
        if opens_at and closes_at and closes_at <= opens_at:
            raise serializers.ValidationError(
                {'closes_at': 'Tanggal tutup lowongan harus lebih lambat dari tanggal buka.'}
            )
        return attrs


class RecruitmentStageSerializer(serializers.ModelSerializer):
    stage_type_label = serializers.CharField(source='get_stage_type_display', read_only=True)
    exam_title = serializers.CharField(source='exam.title', read_only=True, default=None)

    class Meta:
        model = RecruitmentStage
        fields = [
            'id',
            'requisition',
            'stage_order',
            'name',
            'stage_type',
            'stage_type_label',
            'exam',
            'exam_title',
            'min_passing_percentage',
            'is_required',
            'instructions',
            'created_at',
            'updated_at',
        ]
        read_only_fields = [
            'id',
            'requisition',
            'stage_type_label',
            'exam_title',
            'created_at',
            'updated_at',
        ]


class CandidateApplicationSerializer(serializers.ModelSerializer):
    status_label = serializers.CharField(source='get_status_display', read_only=True)
    username = serializers.CharField(source='user.username', read_only=True, default=None)
    current_stage_name = serializers.CharField(
        source='current_stage.name',
        read_only=True,
        default=None,
    )
    current_stage_order = serializers.IntegerField(
        source='current_stage.stage_order',
        read_only=True,
        default=None,
    )

    class Meta:
        model = CandidateApplication
        fields = [
            'id',
            'organization',
            'requisition',
            'user',
            'username',
            'candidate_code',
            'full_name',
            'email',
            'phone_number',
            'source',
            'current_stage',
            'current_stage_name',
            'current_stage_order',
            'status',
            'status_label',
            'hr_notes',
            'applied_at',
            'updated_at',
        ]
        read_only_fields = [
            'id',
            'organization',
            'requisition',
            'user',
            'username',
            'current_stage_name',
            'current_stage_order',
            'status_label',
            'applied_at',
            'updated_at',
        ]


class CandidateBulkImportInputSerializer(serializers.Serializer):
    file = serializers.FileField()
    dry_run = serializers.BooleanField(required=False, default=False)


class CandidateBulkImportRowErrorSerializer(serializers.Serializer):
    row = serializers.IntegerField()
    message = serializers.CharField()


class CandidateBulkImportResultSerializer(serializers.Serializer):
    total_rows = serializers.IntegerField()
    valid_rows = serializers.IntegerField()
    created_count = serializers.IntegerField()
    updated_count = serializers.IntegerField()
    failed_count = serializers.IntegerField()
    dry_run = serializers.BooleanField()
    errors = CandidateBulkImportRowErrorSerializer(many=True)
