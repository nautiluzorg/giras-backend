from decimal import Decimal

from django.conf import settings
from django.db import models


class AssessmentDimension(models.Model):
    """Dynamic profiling dimension (interest, EQ, work style, learning style — zero hard-code)."""

    organization = models.ForeignKey(
        'organizations.Organization',
        on_delete=models.CASCADE,
        related_name='assessment_dimensions',
        null=True,
        blank=True,
        help_text='Kosongkan untuk dimensi global platform; isi untuk dimensi privat organisasi.',
    )
    framework_code = models.CharField(
        max_length=50,
        blank=True,
        default='',
        help_text='Kode kerangka pengelompokan opsional (mis. RIASEC, EQ, WORK_STYLE).',
    )
    code = models.CharField(max_length=50)
    name = models.CharField(max_length=150)
    description = models.TextField(blank=True, default='')
    color_hex = models.CharField(max_length=16, blank=True, default='#1565c0')
    display_order = models.PositiveIntegerField(default=1)
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name='created_assessment_dimensions',
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['framework_code', 'display_order', 'code']
        constraints = [
            models.UniqueConstraint(
                fields=['organization', 'code'],
                name='uniq_assessment_dimension_org_code',
            ),
        ]
        indexes = [
            models.Index(
                fields=['organization', 'is_active', 'framework_code'],
                name='idx_dim_org_active_fw',
            ),
        ]

    def __str__(self):
        prefix = f'[{self.framework_code}] ' if self.framework_code else ''
        return f'{prefix}{self.code} - {self.name}'


class DimensionInterpretationBand(models.Model):
    """Non-diagnostic exploratory narrative & recommendation per score percentage band."""

    dimension = models.ForeignKey(
        AssessmentDimension,
        on_delete=models.CASCADE,
        related_name='interpretation_bands',
    )
    label = models.CharField(max_length=100)
    min_percentage = models.DecimalField(max_digits=6, decimal_places=2, default=Decimal('0.00'))
    max_percentage = models.DecimalField(max_digits=6, decimal_places=2, default=Decimal('100.00'))
    summary = models.TextField()
    recommendations = models.TextField(blank=True, default='')

    class Meta:
        ordering = ['dimension_id', 'min_percentage', 'id']

    def __str__(self):
        return f'{self.dimension.code}: {self.label} ({self.min_percentage}-{self.max_percentage}%)'


class QuestionOptionDimensionWeight(models.Model):
    """Maps a QuestionVersionOption choice to one or more profiling dimensions with weights."""

    option = models.ForeignKey(
        'questions.QuestionVersionOption',
        on_delete=models.CASCADE,
        related_name='dimension_weights',
    )
    dimension = models.ForeignKey(
        AssessmentDimension,
        on_delete=models.PROTECT,
        related_name='option_weights',
    )
    weight = models.DecimalField(max_digits=8, decimal_places=3, default=Decimal('1.000'))

    class Meta:
        ordering = ['option_id', 'dimension_id']
        constraints = [
            models.UniqueConstraint(
                fields=['option', 'dimension'],
                name='uniq_option_dimension_weight',
            ),
        ]

    def __str__(self):
        return f'Option #{self.option_id} -> {self.dimension.code} ({self.weight})'


class AttemptDimensionProfile(models.Model):
    """Computed non-diagnostic dimensional profile snapshot for a finalized Attempt."""

    attempt = models.ForeignKey(
        'attempts.Attempt',
        on_delete=models.CASCADE,
        related_name='dimension_profiles',
    )
    dimension = models.ForeignKey(
        AssessmentDimension,
        on_delete=models.SET_NULL,
        related_name='attempt_profiles',
        null=True,
        blank=True,
    )
    framework_code_snapshot = models.CharField(max_length=50, blank=True, default='')
    dimension_code_snapshot = models.CharField(max_length=50)
    dimension_name_snapshot = models.CharField(max_length=150)
    color_hex_snapshot = models.CharField(max_length=16, blank=True, default='#1565c0')
    raw_score = models.DecimalField(max_digits=10, decimal_places=3, default=Decimal('0.000'))
    max_possible_score = models.DecimalField(
        max_digits=10,
        decimal_places=3,
        default=Decimal('0.000'),
    )
    percentage = models.DecimalField(max_digits=7, decimal_places=3, default=Decimal('0.000'))
    rank = models.PositiveIntegerField(default=1)
    band_label = models.CharField(max_length=100, blank=True, default='')
    interpretation_summary = models.TextField(blank=True, default='')
    recommendations = models.TextField(blank=True, default='')
    calculated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['attempt_id', 'rank', 'dimension_code_snapshot']
        constraints = [
            models.UniqueConstraint(
                fields=['attempt', 'dimension_code_snapshot'],
                name='uniq_attempt_dimension_profile',
            ),
        ]

    def __str__(self):
        return f'Attempt #{self.attempt_id} - {self.dimension_code_snapshot}: {self.percentage}%'
