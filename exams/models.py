from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class Exam(models.Model):
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    category = models.ForeignKey(
        'questions.AssessmentCategory',
        on_delete=models.SET_NULL,
        related_name='exams',
        null=True,
        blank=True,
    )
    duration = models.PositiveIntegerField()
    is_active = models.BooleanField(default=True)
    available_from = models.DateTimeField(null=True, blank=True)
    available_until = models.DateTimeField(null=True, blank=True)
    max_attempts = models.PositiveIntegerField(
        default=0,
        help_text='0 berarti jumlah percobaan tidak dibatasi.',
    )
    passing_score = models.DecimalField(
        max_digits=10,
        decimal_places=3,
        null=True,
        blank=True,
    )
    shuffle_questions = models.BooleanField(default=False)
    shuffle_options = models.BooleanField(default=False)
    show_result_immediately = models.BooleanField(default=True)
    show_explanation = models.BooleanField(default=True)
    is_free = models.BooleanField(default=True)
    # Exam Integrity & Lightweight Proctoring Policies
    require_fullscreen = models.BooleanField(default=False)
    disable_copy_paste = models.BooleanField(default=True)
    max_violations = models.PositiveIntegerField(
        default=0,
        help_text='0 berarti hanya dicatat tanpa batas pelanggaran otomatis.',
    )
    auto_submit_on_violation = models.BooleanField(
        default=False,
        help_text='Jika aktif dan max_violations > 0, ujian otomatis dikumpulkan saat batas tercapai.',
    )

    def __str__(self):
        return self.title


class ExamEnrollment(models.Model):
    class Status(models.TextChoices):
        ACTIVE = 'ACTIVE', 'Active'
        EXPIRED = 'EXPIRED', 'Expired'
        REVOKED = 'REVOKED', 'Revoked'

    exam = models.ForeignKey(
        Exam,
        on_delete=models.PROTECT,
        related_name='enrollments',
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='exam_enrollments',
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.ACTIVE,
    )
    enrolled_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['exam', 'user'],
                name='uniq_exam_enrollment_per_user',
            ),
        ]
        indexes = [
            models.Index(
                fields=['exam', 'user', 'status'],
                name='idx_enrollment_exam_user_st',
            ),
        ]

    def __str__(self):
        return f'{self.user} -> {self.exam} ({self.status})'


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


class AssessmentStimulusSnapshot(models.Model):
    revision = models.ForeignKey(
        AssessmentRevision,
        on_delete=models.PROTECT,
        related_name='stimuli',
    )
    source_stimulus = models.ForeignKey(
        'questions.QuestionStimulus',
        on_delete=models.PROTECT,
        related_name='assessment_snapshots',
        null=True,
        blank=True,
    )
    title_snapshot = models.CharField(max_length=250)
    content_snapshot = models.TextField(blank=True)
    media_url_snapshot = models.CharField(max_length=500, blank=True)
    frozen_at = models.DateTimeField(auto_now_add=True)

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
                    'Snapshot stimulus tidak boleh diubah atau dihapus setelah revision dipublish.'
                )

    def save(self, *args, **kwargs):
        self._ensure_revision_mutable()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        self._ensure_revision_mutable()
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f'{self.revision} - Stimulus {self.title_snapshot}'


class AssessmentSectionSnapshot(models.Model):
    class ScoringMethod(models.TextChoices):
        STANDARD = 'STANDARD', 'Standard (Correct/Incorrect)'
        OPTION_SCORE = 'OPTION_SCORE', 'Weighted Option Score (e.g. TKP)'
        PENALTY = 'PENALTY', 'Standard with Negative Penalty'

    revision = models.ForeignKey(
        AssessmentRevision,
        on_delete=models.PROTECT,
        related_name='sections',
    )
    code = models.CharField(max_length=50)
    name = models.CharField(max_length=200)
    section_order = models.PositiveIntegerField()
    duration_minutes = models.PositiveIntegerField(null=True, blank=True)
    passing_score = models.DecimalField(
        max_digits=10,
        decimal_places=3,
        null=True,
        blank=True,
    )
    scoring_method = models.CharField(
        max_length=20,
        choices=ScoringMethod.choices,
        default=ScoringMethod.STANDARD,
    )
    frozen_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['revision_id', 'section_order']
        constraints = [
            models.UniqueConstraint(
                fields=['revision', 'section_order'],
                name='uniq_assessment_section_order',
            ),
            models.UniqueConstraint(
                fields=['revision', 'code'],
                name='uniq_assessment_section_code',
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
                    'Snapshot section tidak boleh diubah atau dihapus setelah revision dipublish.'
                )

    def save(self, *args, **kwargs):
        self._ensure_revision_mutable()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        self._ensure_revision_mutable()
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f'{self.revision} - {self.code} ({self.name})'


class AssessmentItemSnapshot(models.Model):
    revision = models.ForeignKey(
        AssessmentRevision,
        on_delete=models.PROTECT,
        related_name='items',
    )
    section = models.ForeignKey(
        AssessmentSectionSnapshot,
        on_delete=models.PROTECT,
        related_name='items',
        null=True,
        blank=True,
    )
    stimulus = models.ForeignKey(
        AssessmentStimulusSnapshot,
        on_delete=models.PROTECT,
        related_name='items',
        null=True,
        blank=True,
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
    media_url_snapshot = models.CharField(max_length=500, blank=True)
    explanation_snapshot = models.TextField(blank=True)
    expected_answer_snapshot = models.TextField(blank=True)
    numerical_tolerance_snapshot = models.DecimalField(
        max_digits=10,
        decimal_places=5,
        null=True,
        blank=True,
    )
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
    media_url_snapshot = models.CharField(max_length=500, blank=True)
    option_order = models.PositiveIntegerField()
    is_correct_snapshot = models.BooleanField(default=False)
    option_score_snapshot = models.DecimalField(
        max_digits=8,
        decimal_places=3,
        null=True,
        blank=True,
    )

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
