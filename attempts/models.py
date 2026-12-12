from django.conf import settings
from django.db import models
from django.utils import timezone

from exams.models import Exam


class Attempt(models.Model):

    class Status(models.TextChoices):
        IN_PROGRESS = 'IN_PROGRESS', 'In Progress'
        SUBMITTED = 'SUBMITTED', 'Submitted'
        EXPIRED = 'EXPIRED', 'Expired'

    exam = models.ForeignKey(
        Exam,
        on_delete=models.PROTECT,
        related_name='attempts',
    )

    assessment_revision = models.ForeignKey(
        'exams.AssessmentRevision',
        on_delete=models.PROTECT,
        related_name='attempts',
        null=True,
        blank=True,
    )

    exam_session = models.ForeignKey(
        'exams.ExamSession',
        on_delete=models.PROTECT,
        related_name='attempts',
        null=True,
        blank=True,
    )

    organization = models.ForeignKey(
        'organizations.Organization',
        on_delete=models.SET_NULL,
        related_name='attempts',
        null=True,
        blank=True,
    )

    class_group = models.ForeignKey(
        'organizations.ClassGroup',
        on_delete=models.SET_NULL,
        related_name='attempts',
        null=True,
        blank=True,
    )

    participant = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name='attempts',
        null=True,
        blank=True,
    )

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.IN_PROGRESS,
    )

    started_at = models.DateTimeField(
        auto_now_add=True,
    )

    expires_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    finished_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    last_activity_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    extra_time_minutes = models.PositiveIntegerField(default=0)
    violation_count = models.PositiveIntegerField(default=0)
    active_session_id = models.CharField(max_length=80, blank=True)

    class Meta:
        indexes = [
            models.Index(
                fields=['exam', 'participant', 'status'],
                name='idx_attempt_exam_part_status',
            ),
            models.Index(
                fields=['exam', 'status'],
                name='idx_attempt_exam_status',
            ),
            models.Index(
                fields=['participant', '-started_at'],
                name='idx_attempt_part_started',
            ),
            models.Index(
                fields=['organization', 'exam_session', 'status'],
                name='idx_attempt_org_sess_status',
            ),
            models.Index(
                fields=['class_group', 'status'],
                name='idx_attempt_class_status',
            ),
        ]

    def is_expired(self, now=None) -> bool:
        if self.status == self.Status.EXPIRED:
            return True
        if self.expires_at is None:
            return False
        current_time = now or timezone.now()
        return current_time >= self.expires_at

    def __str__(self):
        return f'Attempt #{self.id} - {self.exam.title}'


class AttemptResponse(models.Model):
    attempt = models.ForeignKey(
        Attempt,
        on_delete=models.PROTECT,
        related_name='responses',
    )
    item = models.ForeignKey(
        'exams.AssessmentItemSnapshot',
        on_delete=models.PROTECT,
        related_name='responses',
    )
    selected_option = models.ForeignKey(
        'exams.AssessmentOptionSnapshot',
        on_delete=models.SET_NULL,
        related_name='responses',
        null=True,
        blank=True,
    )
    selected_options = models.ManyToManyField(
        'exams.AssessmentOptionSnapshot',
        blank=True,
        related_name='multi_select_responses',
    )
    answer_text = models.TextField(blank=True)
    matching_answers = models.JSONField(default=dict, blank=True)
    is_marked_for_review = models.BooleanField(default=False)
    is_correct = models.BooleanField(null=True, blank=True)
    score = models.DecimalField(max_digits=10, decimal_places=3, default=0)
    graded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name='graded_attempt_responses',
        null=True,
        blank=True,
    )
    graded_at = models.DateTimeField(null=True, blank=True)
    grading_notes = models.TextField(blank=True)
    answered_at = models.DateTimeField(auto_now=True)
    submitted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['attempt', 'item'],
                name='uniq_attempt_response_per_item',
            ),
        ]
        ordering = ['attempt_id', 'item_id']

    def __str__(self):
        return f'Attempt #{self.attempt_id} - Item {self.item_id}'


class AttemptScore(models.Model):
    attempt = models.OneToOneField(
        Attempt,
        on_delete=models.PROTECT,
        related_name='score_summary',
    )
    total_score = models.DecimalField(max_digits=10, decimal_places=3, default=0)
    max_score = models.DecimalField(max_digits=10, decimal_places=3, default=0)
    percentage = models.DecimalField(max_digits=7, decimal_places=3, default=0)
    is_passed = models.BooleanField(null=True, blank=True)
    scaled_score = models.DecimalField(max_digits=10, decimal_places=3, null=True, blank=True)
    scaled_score_label = models.CharField(max_length=120, blank=True, default='')
    calculation_version = models.CharField(max_length=50, default='CTT-1')
    calculated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f'Score for Attempt #{self.attempt_id}'


class AttemptSectionScore(models.Model):
    attempt = models.ForeignKey(
        Attempt,
        on_delete=models.PROTECT,
        related_name='section_scores',
    )
    section = models.ForeignKey(
        'exams.AssessmentSectionSnapshot',
        on_delete=models.PROTECT,
        related_name='attempt_scores',
    )
    total_score = models.DecimalField(max_digits=10, decimal_places=3, default=0)
    max_score = models.DecimalField(max_digits=10, decimal_places=3, default=0)
    percentage = models.DecimalField(max_digits=7, decimal_places=3, default=0)
    passing_score = models.DecimalField(max_digits=10, decimal_places=3, null=True, blank=True)
    is_passed = models.BooleanField(null=True, blank=True)
    calculated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['attempt_id', 'section__section_order']
        constraints = [
            models.UniqueConstraint(
                fields=['attempt', 'section'],
                name='uniq_attempt_section_score',
            ),
        ]

    def __str__(self):
        return f'Attempt #{self.attempt_id} - {self.section.code}: {self.total_score}'


class AttemptItemOrder(models.Model):
    """Persists deterministic randomized item & option order per attempt."""

    attempt = models.ForeignKey(
        Attempt,
        on_delete=models.PROTECT,
        related_name='item_orders',
    )
    item = models.ForeignKey(
        'exams.AssessmentItemSnapshot',
        on_delete=models.PROTECT,
        related_name='attempt_orders',
    )
    display_order = models.PositiveIntegerField()
    option_order_ids = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ['attempt_id', 'display_order']
        constraints = [
            models.UniqueConstraint(
                fields=['attempt', 'item'],
                name='uniq_attempt_item_order_item',
            ),
            models.UniqueConstraint(
                fields=['attempt', 'display_order'],
                name='uniq_attempt_item_order_pos',
            ),
        ]

    def __str__(self):
        return f'Attempt #{self.attempt_id} pos {self.display_order} -> item {self.item_id}'


class AttemptProctoringEvent(models.Model):
    class EventType(models.TextChoices):
        TAB_SWITCH = 'TAB_SWITCH', 'Perpindahan Tab / Aplikasi'
        WINDOW_BLUR = 'WINDOW_BLUR', 'Kehilangan Fokus Jendela'
        FULLSCREEN_EXIT = 'FULLSCREEN_EXIT', 'Keluar Mode Layar Penuh'
        COPY_ATTEMPT = 'COPY_ATTEMPT', 'Percobaan Salin / Potong Soal'
        CONTEXT_MENU = 'CONTEXT_MENU', 'Klik Kanan Diblokir'
        MULTIPLE_SESSION = 'MULTIPLE_SESSION', 'Terdeteksi Sesi Ganda / Perangkat Lain'
        FULLSCREEN_ENTER = 'FULLSCREEN_ENTER', 'Masuk Mode Layar Penuh'

    VIOLATION_TYPES = {
        EventType.TAB_SWITCH,
        EventType.WINDOW_BLUR,
        EventType.FULLSCREEN_EXIT,
        EventType.COPY_ATTEMPT,
        EventType.CONTEXT_MENU,
        EventType.MULTIPLE_SESSION,
    }

    attempt = models.ForeignKey(
        Attempt,
        on_delete=models.PROTECT,
        related_name='proctoring_events',
    )
    event_type = models.CharField(
        max_length=30,
        choices=EventType.choices,
    )
    is_violation = models.BooleanField(default=True)
    client_session_id = models.CharField(max_length=80, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=300, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    occurred_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-occurred_at', '-id']
        indexes = [
            models.Index(
                fields=['attempt', 'is_violation', 'occurred_at'],
                name='idx_proct_attempt_viol_at',
            ),
        ]

    def __str__(self):
        return f'Attempt #{self.attempt_id} - {self.event_type} ({self.occurred_at})'


class AssessmentAnalysisRun(models.Model):
    class Status(models.TextChoices):
        DRAFT = 'DRAFT', 'Draft'
        RUNNING = 'RUNNING', 'Running'
        COMPLETED = 'COMPLETED', 'Completed'
        FAILED = 'FAILED', 'Failed'

    revision = models.ForeignKey(
        'exams.AssessmentRevision',
        on_delete=models.PROTECT,
        related_name='analysis_runs',
    )
    attempts = models.ManyToManyField(Attempt, blank=True, related_name='analysis_runs')
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)
    sample_size = models.PositiveIntegerField(default=0)
    methodology = models.CharField(max_length=100, default='CTT')
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name='assessment_analysis_runs',
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    error_message = models.TextField(blank=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.revision} analysis #{self.pk}'


class ItemStatistic(models.Model):
    analysis_run = models.ForeignKey(
        AssessmentAnalysisRun,
        on_delete=models.PROTECT,
        related_name='item_statistics',
    )
    item = models.ForeignKey(
        'exams.AssessmentItemSnapshot',
        on_delete=models.PROTECT,
        related_name='statistics',
    )
    valid_responses = models.PositiveIntegerField(default=0)
    correct_responses = models.PositiveIntegerField(default=0)
    incorrect_responses = models.PositiveIntegerField(default=0)
    omitted_responses = models.PositiveIntegerField(default=0)
    facility_index = models.DecimalField(max_digits=8, decimal_places=5, null=True, blank=True)
    discrimination_index = models.DecimalField(max_digits=8, decimal_places=5, null=True, blank=True)
    point_biserial = models.DecimalField(max_digits=8, decimal_places=5, null=True, blank=True)
    item_total_correlation = models.DecimalField(max_digits=8, decimal_places=5, null=True, blank=True)
    calculated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['analysis_run', 'item'],
                name='uniq_item_statistic_per_analysis',
            ),
        ]


class DistractorStatistic(models.Model):
    analysis_run = models.ForeignKey(
        AssessmentAnalysisRun,
        on_delete=models.PROTECT,
        related_name='distractor_statistics',
    )
    option = models.ForeignKey(
        'exams.AssessmentOptionSnapshot',
        on_delete=models.PROTECT,
        related_name='statistics',
    )
    selection_count = models.PositiveIntegerField(default=0)
    selection_rate = models.DecimalField(max_digits=8, decimal_places=5, null=True, blank=True)
    is_effective = models.BooleanField(null=True, blank=True)
    calculated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['analysis_run', 'option'],
                name='uniq_distractor_statistic_per_analysis',
            ),
        ]


class ReliabilityStatistic(models.Model):
    analysis_run = models.OneToOneField(
        AssessmentAnalysisRun,
        on_delete=models.PROTECT,
        related_name='reliability',
    )
    method = models.CharField(max_length=50)
    coefficient = models.DecimalField(max_digits=8, decimal_places=5, null=True, blank=True)
    item_count = models.PositiveIntegerField(default=0)
    response_count = models.PositiveIntegerField(default=0)
    calculated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f'{self.method} reliability for analysis #{self.analysis_run_id}'


class AttemptAssetPlayLog(models.Model):
    """Server-enforced playback counter for audio/media assets during an exam attempt."""

    attempt = models.ForeignKey(
        Attempt,
        on_delete=models.CASCADE,
        related_name='asset_play_logs',
    )
    asset = models.ForeignKey(
        'exams.AssessmentAssetSnapshot',
        on_delete=models.PROTECT,
        related_name='play_logs',
    )
    play_count = models.PositiveIntegerField(default=0)
    first_played_at = models.DateTimeField(null=True, blank=True)
    last_played_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['attempt', 'asset'],
                name='uniq_attempt_asset_play_log',
            ),
        ]
        indexes = [
            models.Index(
                fields=['attempt', 'asset'],
                name='idx_attempt_asset_play',
            ),
        ]

    def __str__(self):
        return f'Attempt #{self.attempt_id} - Asset #{self.asset_id} ({self.play_count}x)'


class AttemptSectionProgress(models.Model):
    """Tracks server-side per-section timer and lock state for LINEAR_LOCKED_SECTION exams."""

    class Status(models.TextChoices):
        LOCKED = 'LOCKED', 'Terkunci'
        ACTIVE = 'ACTIVE', 'Aktif'
        COMPLETED = 'COMPLETED', 'Selesai'
        EXPIRED = 'EXPIRED', 'Waktu Habis'

    attempt = models.ForeignKey(
        Attempt,
        on_delete=models.CASCADE,
        related_name='section_progresses',
    )
    section = models.ForeignKey(
        'exams.AssessmentSectionSnapshot',
        on_delete=models.PROTECT,
        related_name='attempt_progresses',
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.LOCKED,
    )
    started_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['attempt_id', 'section__section_order']
        constraints = [
            models.UniqueConstraint(
                fields=['attempt', 'section'],
                name='uniq_attempt_section_progress',
            ),
        ]
        indexes = [
            models.Index(
                fields=['attempt', 'status'],
                name='idx_attempt_secprog_status',
            ),
        ]

    def __str__(self):
        return f'Attempt #{self.attempt_id} - Section {self.section_id} ({self.status})'
