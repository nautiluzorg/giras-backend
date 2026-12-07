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
        max_length=20,
        choices=TargetAssessment.choices,
        default=TargetAssessment.CPNS,
    )
    province = models.CharField(max_length=100, blank=True)
    city = models.CharField(max_length=100, blank=True)
    institution_name = models.CharField(max_length=200, blank=True)
    email_verified = models.BooleanField(default=False)
    email_verified_at = models.DateTimeField(null=True, blank=True)
    privacy_consent_accepted_at = models.DateTimeField(null=True, blank=True)
    privacy_policy_version = models.CharField(max_length=20, blank=True, default='1.0')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f'Profile({self.user.username})'
