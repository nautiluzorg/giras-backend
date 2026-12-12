"""Serializers for Competency Framework targets and HR Requisition Reports (Task 3.3)."""

from decimal import Decimal

from rest_framework import serializers

from questions.models import Competency

from .models import RequisitionCompetencyTarget


class RequisitionCompetencyTargetSerializer(serializers.ModelSerializer):
    competency = serializers.PrimaryKeyRelatedField(queryset=Competency.objects.all())
    competency_code = serializers.CharField(source='competency.code', read_only=True)
    competency_name = serializers.CharField(source='competency.name', read_only=True)

    class Meta:
        model = RequisitionCompetencyTarget
        fields = [
            'id',
            'requisition',
            'competency',
            'competency_code',
            'competency_name',
            'target_percentage',
            'weight',
            'is_mandatory',
            'notes',
            'created_at',
            'updated_at',
        ]
        read_only_fields = [
            'id',
            'requisition',
            'competency_code',
            'competency_name',
            'created_at',
            'updated_at',
        ]

    def validate_target_percentage(self, value: Decimal) -> Decimal:
        if value < Decimal('0') or value > Decimal('100'):
            raise serializers.ValidationError(
                'Target persentase kompetensi harus berada di antara 0 dan 100.'
            )
        return value

    def validate_weight(self, value: Decimal) -> Decimal:
        if value <= Decimal('0'):
            raise serializers.ValidationError('Bobot kompetensi harus lebih besar dari 0.')
        return value


class HRReportRequisitionInfoSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    code = serializers.CharField()
    title = serializers.CharField()
    department = serializers.CharField()
    employment_type = serializers.CharField()
    employment_type_label = serializers.CharField()
    status = serializers.CharField()
    status_label = serializers.CharField()
    target_headcount = serializers.IntegerField()


class HRReportSummarySerializer(serializers.Serializer):
    total_candidates = serializers.IntegerField()
    by_status = serializers.DictField(child=serializers.IntegerField())
    by_fit_band = serializers.DictField(child=serializers.IntegerField())
    completed_any_cbt_count = serializers.IntegerField()
    average_cbt_percentage = serializers.FloatField(allow_null=True)
    average_competency_fit_score = serializers.FloatField(allow_null=True)
    total_stages = serializers.IntegerField()
    cbt_stages_count = serializers.IntegerField()
    non_cbt_stages_count = serializers.IntegerField()


class HRReportStageMetaSerializer(serializers.Serializer):
    stage_id = serializers.IntegerField()
    stage_order = serializers.IntegerField()
    name = serializers.CharField()
    stage_type = serializers.CharField()
    stage_type_label = serializers.CharField()
    is_non_cbt = serializers.BooleanField()
    min_passing_percentage = serializers.FloatField(allow_null=True)


class HRReportCompetencyTargetMetaSerializer(serializers.Serializer):
    target_id = serializers.IntegerField(allow_null=True)
    competency_id = serializers.IntegerField()
    competency_code = serializers.CharField()
    competency_name = serializers.CharField()
    target_percentage = serializers.FloatField()
    weight = serializers.FloatField()
    is_mandatory = serializers.BooleanField()
    notes = serializers.CharField()
    source = serializers.CharField()


class HRReportCandidateStageResultSerializer(serializers.Serializer):
    stage_id = serializers.IntegerField()
    stage_order = serializers.IntegerField()
    stage_name = serializers.CharField()
    stage_type = serializers.CharField()
    stage_type_label = serializers.CharField()
    is_non_cbt = serializers.BooleanField()
    min_passing_percentage = serializers.FloatField(allow_null=True)
    invitation_id = serializers.IntegerField(allow_null=True)
    invitation_status = serializers.CharField(allow_null=True)
    attempt_id = serializers.IntegerField(allow_null=True)
    attempt_status = serializers.CharField(allow_null=True)
    total_score = serializers.FloatField(allow_null=True)
    max_score = serializers.FloatField(allow_null=True)
    percentage = serializers.FloatField(allow_null=True)
    meets_stage_threshold = serializers.BooleanField(allow_null=True)
    violation_count = serializers.IntegerField()
    finished_at = serializers.DateTimeField(allow_null=True)
    non_cbt_note = serializers.CharField()


class HRReportCandidateCompetencyScoreSerializer(serializers.Serializer):
    competency_id = serializers.IntegerField()
    competency_code = serializers.CharField()
    competency_name = serializers.CharField()
    target_percentage = serializers.FloatField()
    weight = serializers.FloatField()
    is_mandatory = serializers.BooleanField()
    achieved_percentage = serializers.FloatField(allow_null=True)
    gap_percentage = serializers.FloatField(allow_null=True)
    fit_ratio = serializers.FloatField(allow_null=True)
    meets_target = serializers.BooleanField(allow_null=True)


class HRReportCandidateRowSerializer(serializers.Serializer):
    indicative_rank = serializers.IntegerField()
    application_id = serializers.IntegerField()
    candidate_code = serializers.CharField()
    full_name = serializers.CharField()
    email = serializers.EmailField()
    phone_number = serializers.CharField()
    source = serializers.CharField()
    status = serializers.CharField()
    status_label = serializers.CharField()
    current_stage_id = serializers.IntegerField(allow_null=True)
    current_stage_name = serializers.CharField(allow_null=True)
    applied_at = serializers.DateTimeField()
    completed_cbt_stages = serializers.IntegerField()
    total_cbt_stages = serializers.IntegerField()
    average_cbt_percentage = serializers.FloatField(allow_null=True)
    total_violations = serializers.IntegerField()
    competency_fit_score = serializers.FloatField(allow_null=True)
    evaluated_competency_count = serializers.IntegerField()
    total_competency_targets = serializers.IntegerField()
    mandatory_competencies_met = serializers.BooleanField(allow_null=True)
    fit_band = serializers.CharField()
    fit_band_label = serializers.CharField()
    stage_results = HRReportCandidateStageResultSerializer(many=True)
    competency_scores = HRReportCandidateCompetencyScoreSerializer(many=True)
    hr_notes = serializers.CharField()


class RequisitionHRReportSerializer(serializers.Serializer):
    requisition = HRReportRequisitionInfoSerializer()
    summary = HRReportSummarySerializer()
    stages = HRReportStageMetaSerializer(many=True)
    competency_targets = HRReportCompetencyTargetMetaSerializer(many=True)
    candidates = HRReportCandidateRowSerializer(many=True)
    governance_disclaimer = serializers.CharField()
