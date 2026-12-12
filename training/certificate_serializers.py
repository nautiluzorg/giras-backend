"""Serializers for Learning Gain Analytics and InternalCertificate (Task 3.5)."""

from rest_framework import serializers

from .models import InternalCertificate


class LearningGainProgramInfoSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    code = serializers.CharField()
    title = serializers.CharField()
    category_label = serializers.CharField()
    level_label = serializers.CharField()
    status = serializers.CharField()
    status_label = serializers.CharField()
    passing_percentage = serializers.FloatField()
    has_pre_test = serializers.BooleanField()
    has_post_test = serializers.BooleanField()


class LearningGainSummarySerializer(serializers.Serializer):
    total_enrollments = serializers.IntegerField()
    pre_test_completed_count = serializers.IntegerField()
    post_test_completed_count = serializers.IntegerField()
    paired_count = serializers.IntegerField()
    average_pre_test_percentage = serializers.FloatField(allow_null=True)
    average_post_test_percentage = serializers.FloatField(allow_null=True)
    average_absolute_gain = serializers.FloatField(allow_null=True)
    average_normalized_gain_percentage = serializers.FloatField(allow_null=True)
    improved_count = serializers.IntegerField()
    passed_post_test_count = serializers.IntegerField()
    pass_rate_percentage = serializers.FloatField(allow_null=True)
    certificates_issued_count = serializers.IntegerField()


class LearningGainParticipantRowSerializer(serializers.Serializer):
    enrollment_id = serializers.IntegerField()
    user_id = serializers.IntegerField()
    username = serializers.CharField()
    full_name = serializers.CharField()
    email = serializers.EmailField()
    class_group_name = serializers.CharField(allow_null=True)
    participant_level = serializers.CharField()
    enrollment_status = serializers.CharField()
    enrollment_status_label = serializers.CharField()
    pre_test_percentage = serializers.FloatField(allow_null=True)
    post_test_percentage = serializers.FloatField(allow_null=True)
    absolute_gain = serializers.FloatField(allow_null=True)
    normalized_gain_percentage = serializers.FloatField(allow_null=True)
    passed_post_test = serializers.BooleanField(allow_null=True)
    completed_required_modules = serializers.IntegerField()
    total_required_cbt_modules = serializers.IntegerField()
    certificate_eligible = serializers.BooleanField()
    ineligibility_reasons = serializers.ListField(child=serializers.CharField())
    active_certificate_id = serializers.IntegerField(allow_null=True)
    active_certificate_code = serializers.CharField(allow_null=True)


class TrainingLearningGainReportSerializer(serializers.Serializer):
    program = LearningGainProgramInfoSerializer()
    summary = LearningGainSummarySerializer()
    participants = LearningGainParticipantRowSerializer(many=True)
    disclaimer = serializers.CharField()


class InternalCertificateSerializer(serializers.ModelSerializer):
    status_label = serializers.CharField(source='get_status_display', read_only=True)
    is_official_certification = serializers.SerializerMethodField()
    effective_disclaimer = serializers.SerializerMethodField()

    class Meta:
        model = InternalCertificate
        fields = [
            'id',
            'organization',
            'program',
            'enrollment',
            'user',
            'certificate_code',
            'status',
            'status_label',
            'is_official_certification',
            'recipient_name',
            'organization_name',
            'program_code',
            'program_title',
            'category_label',
            'level_label',
            'pre_test_percentage',
            'post_test_percentage',
            'learning_gain_delta',
            'signatory_name',
            'signatory_title',
            'effective_disclaimer',
            'issued_at',
            'revoked_at',
            'revoked_reason',
        ]
        read_only_fields = fields

    def get_is_official_certification(self, obj: InternalCertificate) -> bool:
        return False

    def get_effective_disclaimer(self, obj: InternalCertificate) -> str:
        return obj.get_effective_disclaimer()


class IssueCertificatesInputSerializer(serializers.Serializer):
    enrollment_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        min_length=1,
    )
    signatory_name = serializers.CharField(max_length=150, required=False, allow_blank=True, default='')
    signatory_title = serializers.CharField(max_length=150, required=False, allow_blank=True, default='')
    disclaimer_text = serializers.CharField(required=False, allow_blank=True, default='')
    force = serializers.BooleanField(required=False, default=False)


class IssueCertificateErrorItemSerializer(serializers.Serializer):
    enrollment_id = serializers.IntegerField()
    message = serializers.CharField()


class IssueCertificatesResultSerializer(serializers.Serializer):
    issued_count = serializers.IntegerField()
    skipped_count = serializers.IntegerField()
    failed_count = serializers.IntegerField()
    certificates = InternalCertificateSerializer(many=True)
    errors = IssueCertificateErrorItemSerializer(many=True)


class RevokeCertificateInputSerializer(serializers.Serializer):
    reason = serializers.CharField(required=False, allow_blank=True, default='')


class PublicCertificateVerifySerializer(serializers.Serializer):
    """Public verification response with zero sensitive PII (no email/phone) & Bagian 14 compliance."""

    certificate_code = serializers.CharField()
    is_valid = serializers.BooleanField()
    status = serializers.CharField()
    status_label = serializers.CharField()
    is_official_certification = serializers.BooleanField()
    recipient_name = serializers.CharField()
    organization_name = serializers.CharField()
    program_code = serializers.CharField()
    program_title = serializers.CharField()
    category_label = serializers.CharField()
    level_label = serializers.CharField()
    pre_test_percentage = serializers.FloatField(allow_null=True)
    post_test_percentage = serializers.FloatField(allow_null=True)
    learning_gain_delta = serializers.FloatField(allow_null=True)
    signatory_name = serializers.CharField()
    signatory_title = serializers.CharField()
    issued_at = serializers.DateTimeField()
    revoked_at = serializers.DateTimeField(allow_null=True)
    revoked_reason = serializers.CharField()
    effective_disclaimer = serializers.CharField()
