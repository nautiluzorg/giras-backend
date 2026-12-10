from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from .models import QuestionIssueReport
from .services.issues import get_active_revision_usage


class ActiveRevisionUsageSerializer(serializers.Serializer):
    revision_id = serializers.IntegerField()
    exam_id = serializers.IntegerField()
    exam_title = serializers.CharField()
    revision_number = serializers.IntegerField()
    item_id = serializers.IntegerField()
    question_order = serializers.IntegerField()


class QuestionIssueReportSerializer(serializers.ModelSerializer):
    question_code = serializers.CharField(source='question.code', read_only=True)
    version_number = serializers.IntegerField(source='question_version.version_number', read_only=True)
    version_workflow_status = serializers.CharField(
        source='question_version.workflow_status',
        read_only=True,
    )
    issue_type_label = serializers.CharField(source='get_issue_type_display', read_only=True)
    report_status_label = serializers.CharField(source='get_report_status_display', read_only=True)
    reported_by_username = serializers.CharField(
        source='reported_by.username',
        read_only=True,
        default=None,
    )
    resolved_by_username = serializers.CharField(
        source='resolved_by.username',
        read_only=True,
        default=None,
    )
    is_used_in_active_revision = serializers.SerializerMethodField()
    active_revision_usages = serializers.SerializerMethodField()

    class Meta:
        model = QuestionIssueReport
        fields = [
            'id',
            'question',
            'question_code',
            'question_version',
            'version_number',
            'version_workflow_status',
            'assessment_item',
            'attempt',
            'reported_by',
            'reported_by_username',
            'issue_type',
            'issue_type_label',
            'description',
            'report_status',
            'report_status_label',
            'resolution_notes',
            'resolved_by',
            'resolved_by_username',
            'resolved_at',
            'is_used_in_active_revision',
            'active_revision_usages',
            'created_at',
            'updated_at',
        ]
        read_only_fields = fields

    def _get_usages(self, obj) -> list[dict]:
        cache_attr = '_cached_active_revision_usages'
        cached = getattr(obj, cache_attr, None)
        if cached is None:
            cached = get_active_revision_usage(obj.question_version)
            setattr(obj, cache_attr, cached)
        return cached

    def get_is_used_in_active_revision(self, obj) -> bool:
        return bool(self._get_usages(obj))

    @extend_schema_field(ActiveRevisionUsageSerializer(many=True))
    def get_active_revision_usages(self, obj) -> list[dict]:
        return self._get_usages(obj)


class QuestionIssueReportCreateSerializer(serializers.Serializer):
    issue_type = serializers.ChoiceField(choices=QuestionIssueReport.IssueType.choices)
    description = serializers.CharField(min_length=10, max_length=2000)
    question_version_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    attempt_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    assessment_item_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)


class QuestionIssueReportUpdateSerializer(serializers.Serializer):
    report_status = serializers.ChoiceField(choices=QuestionIssueReport.ReportStatus.choices)
    resolution_notes = serializers.CharField(
        required=False,
        allow_blank=True,
        max_length=2000,
    )
    retire_version = serializers.BooleanField(required=False, default=False)


class QuestionIssueReportResolutionResponseSerializer(serializers.Serializer):
    report = QuestionIssueReportSerializer()
    version_retired = serializers.BooleanField()
    active_revision_usages = ActiveRevisionUsageSerializer(many=True)
