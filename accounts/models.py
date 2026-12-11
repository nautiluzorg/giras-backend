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
