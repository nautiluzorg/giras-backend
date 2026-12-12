from django.conf import settings
from django.db import models


class ParticipantProfile(models.Model):
    class TargetAssessment(models.TextChoices):
        CPNS = 'CPNS', 'Persiapan CPNS'
        UTBK = 'UTBK', 'UTBK-SNBT'
        KEDINASAN = 'KEDINASAN', 'Sekolah Kedinasan'
        SD = 'SD', 'Pelajar SD'
        SMP = 'SMP', 'Pelajar SMP'
        SMA = 'SMA', 'Pelajar SMA'
        GENERAL = 'GENERAL', 'Umum / Institusi'

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='profile',
    )
    full_name = models.CharField(max_length=150, blank=True)
    avatar_url = models.CharField(max_length=500, blank=True, default='')
    avatar_storage_path = models.CharField(max_length=500, blank=True, default='')
    phone_number = models.CharField(max_length=30, blank=True)
    target_assessment = models.CharField(
        max_length=50,
        blank=True,
        default=TargetAssessment.GENERAL,
    )
    education_level = models.ForeignKey(
        'questions.EducationLevel',
        on_delete=models.SET_NULL,
        related_name='participant_profiles',
        null=True,
        blank=True,
    )
    target_exam_category = models.ForeignKey(
        'questions.AssessmentCategory',
        on_delete=models.SET_NULL,
        related_name='participant_profiles',
        null=True,
        blank=True,
    )
    province = models.CharField(max_length=100, blank=True)
    city = models.CharField(max_length=100, blank=True)
    institution_name = models.CharField(max_length=200, blank=True)
    email_verified = models.BooleanField(default=False)
    email_verified_at = models.DateTimeField(null=True, blank=True)
    must_change_password = models.BooleanField(default=False)
    allow_public_ranking = models.BooleanField(default=True)
    privacy_consent_accepted_at = models.DateTimeField(null=True, blank=True)
    privacy_policy_version = models.CharField(max_length=20, blank=True, default='1.0')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f'Profile({self.user.username})'


class AuditLog(models.Model):
    class Action(models.TextChoices):
        GRADE_UPDATED = 'GRADE_UPDATED', 'Manual Grade Updated'
        ORDER_APPROVED = 'ORDER_APPROVED', 'Order Approved Manually'
        ORDER_CANCELLED = 'ORDER_CANCELLED', 'Order Cancelled'
        ORDER_REFUNDED = 'ORDER_REFUNDED', 'Order Refunded'
        PACKAGE_CREATED = 'PACKAGE_CREATED', 'Package Created'
        PACKAGE_UPDATED = 'PACKAGE_UPDATED', 'Package Updated'
        VOUCHER_CREATED = 'VOUCHER_CREATED', 'Voucher Created'
        VOUCHER_BATCH_CREATED = 'VOUCHER_BATCH_CREATED', 'Voucher Batch Created'
        EXAM_CREATED = 'EXAM_CREATED', 'Exam Created'
        EXAM_UPDATED = 'EXAM_UPDATED', 'Exam Updated'
        REVISION_PUBLISHED = 'REVISION_PUBLISHED', 'Assessment Revision Published'
        ROLE_ASSIGNED = 'ROLE_ASSIGNED', 'Role Assigned'
        ACCOUNT_DEACTIVATED = 'ACCOUNT_DEACTIVATED', 'Account Deactivated'
        ORG_CREATED = 'ORG_CREATED', 'Organization Created'
        ORG_UPDATED = 'ORG_UPDATED', 'Organization Updated'
        ORG_MEMBER_ADDED = 'ORG_MEMBER_ADDED', 'Organization Member Added'
        ORG_MEMBER_UPDATED = 'ORG_MEMBER_UPDATED', 'Organization Member Updated'
        ORG_MEMBERS_IMPORTED = 'ORG_MEMBERS_IMPORTED', 'Organization Members Imported'
        CLASS_GROUP_CREATED = 'CLASS_GROUP_CREATED', 'Class Group Created'
        CLASS_GROUP_UPDATED = 'CLASS_GROUP_UPDATED', 'Class Group Updated'
        ATTEMPT_TIME_EXTENDED = 'ATTEMPT_TIME_EXTENDED', 'Attempt Time Extended'
        ATTEMPT_FORCE_SUBMITTED = 'ATTEMPT_FORCE_SUBMITTED', 'Attempt Force Submitted'
        SUBSCRIPTION_PLAN_CREATED = 'SUBSCRIPTION_PLAN_CREATED', 'Subscription Plan Created'
        SUBSCRIPTION_PLAN_UPDATED = 'SUBSCRIPTION_PLAN_UPDATED', 'Subscription Plan Updated'
        ORG_SUBSCRIPTION_CREATED = 'ORG_SUBSCRIPTION_CREATED', 'Organization Subscription Created'
        ORG_SUBSCRIPTION_UPDATED = 'ORG_SUBSCRIPTION_UPDATED', 'Organization Subscription Updated'
        REQUISITION_CREATED = 'REQUISITION_CREATED', 'Job Requisition Created'
        REQUISITION_UPDATED = 'REQUISITION_UPDATED', 'Job Requisition Updated'
        CANDIDATE_CREATED = 'CANDIDATE_CREATED', 'Candidate Application Created'
        CANDIDATE_STAGE_UPDATED = 'CANDIDATE_STAGE_UPDATED', 'Candidate Stage/Status Updated'
        CANDIDATES_IMPORTED = 'CANDIDATES_IMPORTED', 'Candidates Imported (CSV)'
        INVITATION_CREATED = 'INVITATION_CREATED', 'Assessment Invitation Created'
        INVITATION_REVOKED = 'INVITATION_REVOKED', 'Assessment Invitation Revoked'
        INVITATION_STARTED = 'INVITATION_STARTED', 'Assessment Invitation Started'
        COMPETENCY_TARGET_UPDATED = (
            'COMPETENCY_TARGET_UPDATED',
            'Requisition Competency Target Updated',
        )
        TRAINING_PROGRAM_CREATED = 'TRAINING_PROGRAM_CREATED', 'Training Program Created'
        TRAINING_PROGRAM_UPDATED = 'TRAINING_PROGRAM_UPDATED', 'Training Program Updated'
        TRAINING_ENROLLMENT_CREATED = 'TRAINING_ENROLLMENT_CREATED', 'Training Enrollment Created'
        TRAINING_ENROLLMENT_UPDATED = 'TRAINING_ENROLLMENT_UPDATED', 'Training Enrollment Updated'
        CERTIFICATE_ISSUED = 'CERTIFICATE_ISSUED', 'Internal Certificate Issued'
        CERTIFICATE_REVOKED = 'CERTIFICATE_REVOKED', 'Internal Certificate Revoked'
        B2C_PLAN_CREATED = 'B2C_PLAN_CREATED', 'B2C Subscription Plan Created'
        B2C_PLAN_UPDATED = 'B2C_PLAN_UPDATED', 'B2C Subscription Plan Updated'
        USER_SUBSCRIPTION_ACTIVATED = (
            'USER_SUBSCRIPTION_ACTIVATED',
            'B2C User Subscription Activated',
        )
        USER_SUBSCRIPTION_CANCELLED = (
            'USER_SUBSCRIPTION_CANCELLED',
            'B2C User Subscription Cancelled',
        )
        PERSONAL_DATA_EXPORTED = 'PERSONAL_DATA_EXPORTED', 'Personal Data Exported (UU PDP)'
        ORG_API_KEY_CREATED = 'ORG_API_KEY_CREATED', 'Organization API Key Created'
        ORG_API_KEY_REVOKED = 'ORG_API_KEY_REVOKED', 'Organization API Key Revoked'
        ORG_WEBHOOK_CREATED = 'ORG_WEBHOOK_CREATED', 'Organization Webhook Created'
        ORG_WEBHOOK_UPDATED = 'ORG_WEBHOOK_UPDATED', 'Organization Webhook Updated'
        ORG_WEBHOOK_DELETED = 'ORG_WEBHOOK_DELETED', 'Organization Webhook Deleted'

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name='audit_logs',
        null=True,
        blank=True,
    )
    action = models.CharField(max_length=64, choices=Action.choices)
    target_type = models.CharField(max_length=64)
    target_id = models.CharField(max_length=64, blank=True, default='')
    summary = models.CharField(max_length=255, blank=True, default='')
    before_data = models.JSONField(default=dict, blank=True)
    after_data = models.JSONField(default=dict, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    request_id = models.CharField(max_length=64, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at', '-id']
        indexes = [
            models.Index(fields=['target_type', 'target_id'], name='idx_audit_target'),
            models.Index(fields=['action', '-created_at'], name='idx_audit_action_created'),
            models.Index(fields=['actor', '-created_at'], name='idx_audit_actor_created'),
        ]

    def __str__(self):
        return f'AuditLog({self.action} {self.target_type}:{self.target_id})'
