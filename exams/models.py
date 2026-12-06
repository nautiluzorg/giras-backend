from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class Exam(models.Model):
    title = models.CharField(max_length=200)
    duration = models.PositiveIntegerField()
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return self.title


class AssessmentBlueprint(models.Model):
    code = models.CharField(max_length=50, unique=True)
    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    category = models.ForeignKey(
        'questions.AssessmentCategory',
        on_delete=models.SET_NULL,
        related_name='assessment_blueprints',
        null=True,
        blank=True,
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name='assessment_blueprints',
        null=True,
        blank=True,
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class BlueprintRule(models.Model):
    class SelectionStrategy(models.TextChoices):
        RANDOM = 'RANDOM', 'Random'
        MANUAL = 'MANUAL', 'Manual'

    blueprint = models.ForeignKey(
        AssessmentBlueprint,
        on_delete=models.PROTECT,
        related_name='rules',
    )
    subject = models.ForeignKey(
        'questions.Subject',
        on_delete=models.SET_NULL,
        related_name='blueprint_rules',
        null=True,
        blank=True,
    )
    topic = models.ForeignKey(
        'questions.Topic',
        on_delete=models.SET_NULL,
        related_name='blueprint_rules',
        null=True,
        blank=True,
    )
    competency = models.ForeignKey(
        'questions.Competency',
        on_delete=models.SET_NULL,
        related_name='blueprint_rules',
        null=True,
        blank=True,
    )
    cognitive_level = models.ForeignKey(
        'questions.CognitiveLevel',
        on_delete=models.SET_NULL,
        related_name='blueprint_rules',
        null=True,
        blank=True,
    )
    difficulty_code = models.CharField(max_length=20, blank=True)
    question_type = models.CharField(max_length=30, blank=True)
    quantity = models.PositiveIntegerField()
    weight = models.DecimalField(max_digits=8, decimal_places=3, default=1)
    selection_strategy = models.CharField(
        max_length=10,
        choices=SelectionStrategy.choices,
        default=SelectionStrategy.RANDOM,
    )

    class Meta:
        ordering = ['blueprint_id', 'id']

    def __str__(self):
        return f'{self.blueprint.name} rule #{self.pk}'


class AssessmentRevision(models.Model):
    class Status(models.TextChoices):
        LEGACY_IMPORTED = 'LEGACY_IMPORTED', 'Legacy imported'
        DRAFT = 'DRAFT', 'Draft'
        PUBLISHED = 'PUBLISHED', 'Published'
        RETIRED = 'RETIRED', 'Retired'

    exam = models.ForeignKey(
        Exam,
        on_delete=models.PROTECT,
        related_name='revisions',
    )
    blueprint = models.ForeignKey(
        AssessmentBlueprint,
        on_delete=models.SET_NULL,
        related_name='revisions',
        null=True,
        blank=True,
    )
    revision_number = models.PositiveIntegerField()
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.DRAFT,
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name='assessment_revisions',
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    published_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['exam_id', 'revision_number']
        constraints = [
            models.UniqueConstraint(
                fields=['exam', 'revision_number'],
                name='uniq_assessment_revision_number',
            ),
        ]
        indexes = [
            models.Index(
                fields=['exam', 'status', 'revision_number'],
                name='idx_rev_exam_status_num',
            ),
        ]

    @property
    def is_frozen(self) -> bool:
        return self.status in {self.Status.PUBLISHED, self.Status.RETIRED}

    def __str__(self):
        return f'{self.exam.title} revision {self.revision_number}'


class AssessmentItemSnapshot(models.Model):
    revision = models.ForeignKey(
        AssessmentRevision,
        on_delete=models.PROTECT,
        related_name='items',
    )
    question_version = models.ForeignKey(
        'questions.QuestionVersion',
        on_delete=models.PROTECT,
        related_name='assessment_snapshots',
    )
    question_order = models.PositiveIntegerField()
    weight = models.DecimalField(max_digits=8, decimal_places=3, default=1)
    scoring_rule = models.CharField(max_length=50, default='SINGLE_CORRECT')
    question_type_snapshot = models.CharField(max_length=30, default='SINGLE_CHOICE')
    question_text_snapshot = models.TextField()
    explanation_snapshot = models.TextField(blank=True)
    frozen_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['revision_id', 'question_order']
        constraints = [
            models.UniqueConstraint(
                fields=['revision', 'question_order'],
                name='uniq_assessment_item_order',
            ),
        ]

    def _ensure_revision_mutable(self):
        if self.revision_id:
            status = (
                AssessmentRevision.objects
                .filter(pk=self.revision_id)
                .values_list('status', flat=True)
                .first()
            )
            if status in {
                AssessmentRevision.Status.PUBLISHED,
                AssessmentRevision.Status.RETIRED,
            }:
                raise ValidationError(
                    'Snapshot item tidak boleh dibuat, diubah, atau dihapus setelah revision dipublish.'
                )

    def save(self, *args, **kwargs):
        self._ensure_revision_mutable()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        self._ensure_revision_mutable()
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f'{self.revision} - Item {self.question_order}'


class AssessmentOptionSnapshot(models.Model):
    item = models.ForeignKey(
        AssessmentItemSnapshot,
        on_delete=models.PROTECT,
        related_name='options',
    )
    source_option = models.ForeignKey(
        'questions.QuestionVersionOption',
        on_delete=models.PROTECT,
        related_name='assessment_snapshots',
    )
    option_text_snapshot = models.TextField()
    option_order = models.PositiveIntegerField()
    is_correct_snapshot = models.BooleanField(default=False)

    class Meta:
        ordering = ['item_id', 'option_order']
        constraints = [
            models.UniqueConstraint(
                fields=['item', 'option_order'],
                name='uniq_assessment_option_order',
            ),
        ]

    def _ensure_revision_mutable(self):
        if self.item_id:
            status = (
                AssessmentItemSnapshot.objects
                .filter(pk=self.item_id)
                .values_list('revision__status', flat=True)
                .first()
            )
            if status in {
                AssessmentRevision.Status.PUBLISHED,
                AssessmentRevision.Status.RETIRED,
            }:
                raise ValidationError(
                    'Snapshot opsi tidak boleh dibuat, diubah, atau dihapus setelah revision dipublish.'
                )

    def save(self, *args, **kwargs):
        self._ensure_revision_mutable()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        self._ensure_revision_mutable()
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f'{self.item} - Option {self.option_order}'
