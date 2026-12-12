import secrets

from django.conf import settings
from django.db import models
from django.utils import timezone

from exams.models import Exam


class MarketCategory(models.Model):
    code = models.CharField(max_length=50, unique=True)
    name = models.CharField(max_length=150)
    description = models.TextField(blank=True)
    display_order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['display_order', 'name']

    def __str__(self):
        return self.name


class EducationLevel(models.Model):
    code = models.CharField(max_length=50, unique=True)
    name = models.CharField(max_length=150)
    description = models.TextField(blank=True)
    market_category = models.ForeignKey(
        MarketCategory,
        on_delete=models.SET_NULL,
        related_name='education_levels',
        null=True,
        blank=True,
    )
    display_order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['display_order', 'name']

    def __str__(self):
        return self.name


class ExamType(models.Model):
    code = models.CharField(max_length=50, unique=True)
    name = models.CharField(max_length=150)
    description = models.TextField(blank=True)
    display_order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['display_order', 'name']

    def __str__(self):
        return self.name


class AssessmentCategory(models.Model):
    code = models.CharField(max_length=50, unique=True)
    name = models.CharField(max_length=150)
    description = models.TextField(blank=True)
    market_category = models.ForeignKey(
        MarketCategory,
        on_delete=models.SET_NULL,
        related_name='exam_categories',
        null=True,
        blank=True,
    )
    education_levels = models.ManyToManyField(
        EducationLevel,
        blank=True,
        related_name='exam_categories',
    )
    display_order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['display_order', 'name']

    def __str__(self):
        return self.name


class ExamPromptProfile(models.Model):
    """Configurable AI question-generation profile stored in database."""

    code = models.CharField(max_length=50, unique=True)
    name = models.CharField(max_length=150)
    guideline = models.TextField()
    exam_category = models.ForeignKey(
        AssessmentCategory,
        on_delete=models.SET_NULL,
        related_name='prompt_profiles',
        null=True,
        blank=True,
    )
    education_level = models.ForeignKey(
        EducationLevel,
        on_delete=models.SET_NULL,
        related_name='prompt_profiles',
        null=True,
        blank=True,
    )
    default_option_count = models.PositiveSmallIntegerField(default=4)
    default_weighted_scoring = models.BooleanField(default=False)
    default_use_katex = models.BooleanField(default=False)
    display_order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['display_order', 'name']

    def save(self, *args, **kwargs):
        if self.code:
            self.code = self.code.strip().upper()
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.code} - {self.name}'


class Subject(models.Model):
    code = models.CharField(max_length=50, unique=True)
    name = models.CharField(max_length=150)
    description = models.TextField(blank=True)
    categories = models.ManyToManyField(
        AssessmentCategory,
        blank=True,
        related_name='subjects',
    )
    education_levels = models.ManyToManyField(
        EducationLevel,
        blank=True,
        related_name='subjects',
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class Topic(models.Model):
    subject = models.ForeignKey(
        Subject,
        on_delete=models.PROTECT,
        related_name='topics',
    )
    code = models.CharField(max_length=50)
    name = models.CharField(max_length=150)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['name']
        constraints = [
            models.UniqueConstraint(
                fields=['subject', 'code'],
                name='uniq_topic_code_per_subject',
            ),
        ]

    def __str__(self):
        return f'{self.subject.name} - {self.name}'


class Subtopic(models.Model):
    topic = models.ForeignKey(
        Topic,
        on_delete=models.PROTECT,
        related_name='subtopics',
    )
    code = models.CharField(max_length=50)
    name = models.CharField(max_length=150)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['name']
        constraints = [
            models.UniqueConstraint(
                fields=['topic', 'code'],
                name='uniq_subtopic_code_per_topic',
            ),
        ]

    def __str__(self):
        return f'{self.topic} - {self.name}'


class Competency(models.Model):
    code = models.CharField(max_length=50, unique=True)
    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class LearningObjective(models.Model):
    code = models.CharField(max_length=50, unique=True)
    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['code']

    def __str__(self):
        return f'{self.code} - {self.name}'


class LearningIndicator(models.Model):
    objective = models.ForeignKey(
        LearningObjective,
        on_delete=models.PROTECT,
        related_name='indicators',
        null=True,
        blank=True,
    )
    code = models.CharField(max_length=50, unique=True)
    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['code']

    def __str__(self):
        return f'{self.code} - {self.name}'


class CognitiveFramework(models.Model):
    code = models.CharField(max_length=50, unique=True)
    name = models.CharField(max_length=150)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class CognitiveLevel(models.Model):
    framework = models.ForeignKey(
        CognitiveFramework,
        on_delete=models.PROTECT,
        related_name='levels',
    )
    code = models.CharField(max_length=50)
    name = models.CharField(max_length=150)
    order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['framework', 'order']
        constraints = [
            models.UniqueConstraint(
                fields=['framework', 'code'],
                name='uniq_cognitive_level_per_framework',
            ),
        ]

    def __str__(self):
        return f'{self.framework.name} - {self.name}'


class KnowledgeDimension(models.Model):
    code = models.CharField(max_length=50, unique=True)
    name = models.CharField(max_length=150)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class QuestionSource(models.Model):
    class SourceType(models.TextChoices):
        INTERNAL = 'INTERNAL', 'Internal'
        REFERENCE = 'REFERENCE', 'Reference'
        IMPORT = 'IMPORT', 'Import'
        AI_GENERATED = 'AI_GENERATED', 'AI generated'
        OTHER = 'OTHER', 'Other'

    source_type = models.CharField(
        max_length=20,
        choices=SourceType.choices,
        default=SourceType.INTERNAL,
    )
    name = models.CharField(max_length=200)
    rights_owner = models.CharField(max_length=200, blank=True, default='')
    license_type = models.CharField(max_length=100, blank=True, default='')
    citation = models.TextField(blank=True)
    url = models.URLField(blank=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class Tag(models.Model):
    name = models.CharField(max_length=100)
    slug = models.SlugField(max_length=120, unique=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class ContentVisibility(models.TextChoices):
    PLATFORM_PUBLIC = 'PLATFORM_PUBLIC', 'Publik Platform (Global)'
    ORG_PRIVATE = 'ORG_PRIVATE', 'Privat Organisasi'
    ORG_SHARED = 'ORG_SHARED', 'Dibagikan Organisasi'


class QuestionStimulus(models.Model):
    """Shared reading passage, case study, table, or media attached to one or more questions."""

    title = models.CharField(max_length=250)
    content = models.TextField(blank=True)
    media_url = models.CharField(max_length=500, blank=True)
    organization = models.ForeignKey(
        'organizations.Organization',
        on_delete=models.SET_NULL,
        related_name='question_stimuli',
        null=True,
        blank=True,
    )
    visibility = models.CharField(
        max_length=20,
        choices=ContentVisibility.choices,
        default=ContentVisibility.PLATFORM_PUBLIC,
    )
    source = models.ForeignKey(
        QuestionSource,
        on_delete=models.SET_NULL,
        related_name='stimuli',
        null=True,
        blank=True,
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name='created_stimuli',
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['organization', 'visibility'], name='idx_stimulus_org_vis'),
        ]

    def __str__(self):
        return self.title


class QuestionBank(models.Model):
    code = models.CharField(max_length=50, unique=True)
    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    organization = models.ForeignKey(
        'organizations.Organization',
        on_delete=models.SET_NULL,
        related_name='question_banks',
        null=True,
        blank=True,
    )
    visibility = models.CharField(
        max_length=20,
        choices=ContentVisibility.choices,
        default=ContentVisibility.PLATFORM_PUBLIC,
    )
    categories = models.ManyToManyField(
        AssessmentCategory,
        blank=True,
        related_name='question_banks',
    )
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name='owned_question_banks',
        null=True,
        blank=True,
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']
        indexes = [
            models.Index(
                fields=['organization', 'visibility', 'is_active'],
                name='idx_qbank_org_vis_active',
            ),
        ]

    def __str__(self):
        return self.name


class Question(models.Model):
    class QuestionType(models.TextChoices):
        SINGLE_CHOICE = 'SINGLE_CHOICE', 'Single choice'
        MULTIPLE_CHOICE = 'MULTIPLE_CHOICE', 'Multiple choice'
        TRUE_FALSE = 'TRUE_FALSE', 'True / False'
        SHORT_ANSWER = 'SHORT_ANSWER', 'Short answer'
        ESSAY = 'ESSAY', 'Essay'
        NUMERICAL = 'NUMERICAL', 'Numerical'
        MATCHING = 'MATCHING', 'Matching'
        PASSAGE_BASED = 'PASSAGE_BASED', 'Passage based'

    class Difficulty(models.TextChoices):
        VERY_EASY = 'VERY_EASY', 'Very easy'
        EASY = 'EASY', 'Easy'
        MEDIUM = 'MEDIUM', 'Medium'
        HARD = 'HARD', 'Hard'
        VERY_HARD = 'VERY_HARD', 'Very hard'

    exam = models.ForeignKey(
        Exam,
        on_delete=models.CASCADE,
        related_name='questions',
        null=True,
        blank=True,
    )
    code = models.CharField(max_length=64, unique=True, blank=True, default='')
    organization = models.ForeignKey(
        'organizations.Organization',
        on_delete=models.SET_NULL,
        related_name='questions',
        null=True,
        blank=True,
    )
    visibility = models.CharField(
        max_length=20,
        choices=ContentVisibility.choices,
        default=ContentVisibility.PLATFORM_PUBLIC,
    )
    question_text = models.TextField()
    order = models.PositiveIntegerField()
    is_active = models.BooleanField(default=True)

    # Nullable metadata keeps existing records and candidate delivery intact
    # while questions are classified incrementally.
    category = models.ForeignKey(
        AssessmentCategory,
        on_delete=models.SET_NULL,
        related_name='questions',
        null=True,
        blank=True,
    )
    education_level = models.ForeignKey(
        EducationLevel,
        on_delete=models.SET_NULL,
        related_name='questions',
        null=True,
        blank=True,
    )
    subject = models.ForeignKey(
        Subject,
        on_delete=models.SET_NULL,
        related_name='questions',
        null=True,
        blank=True,
    )
    topic = models.ForeignKey(
        Topic,
        on_delete=models.SET_NULL,
        related_name='questions',
        null=True,
        blank=True,
    )
    subtopic = models.ForeignKey(
        Subtopic,
        on_delete=models.SET_NULL,
        related_name='questions',
        null=True,
        blank=True,
    )
    cognitive_level = models.ForeignKey(
        CognitiveLevel,
        on_delete=models.SET_NULL,
        related_name='questions',
        null=True,
        blank=True,
    )
    knowledge_dimension = models.ForeignKey(
        KnowledgeDimension,
        on_delete=models.SET_NULL,
        related_name='questions',
        null=True,
        blank=True,
    )
    source = models.ForeignKey(
        QuestionSource,
        on_delete=models.SET_NULL,
        related_name='questions',
        null=True,
        blank=True,
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name='authored_questions',
        null=True,
        blank=True,
    )
    competencies = models.ManyToManyField(
        Competency,
        blank=True,
        related_name='questions',
    )
    learning_objectives = models.ManyToManyField(
        LearningObjective,
        blank=True,
        related_name='questions',
    )
    learning_indicators = models.ManyToManyField(
        LearningIndicator,
        blank=True,
        related_name='questions',
    )
    tags = models.ManyToManyField(Tag, blank=True, related_name='questions')
    question_type = models.CharField(
        max_length=30,
        choices=QuestionType.choices,
        default=QuestionType.SINGLE_CHOICE,
    )
    difficulty = models.CharField(
        max_length=20,
        choices=Difficulty.choices,
        blank=True,
        default='',
    )
    language = models.CharField(max_length=10, default='id')
    estimated_time_seconds = models.PositiveIntegerField(null=True, blank=True)
    valid_until = models.DateField(null=True, blank=True)
    explanation = models.TextField(blank=True)
    is_ai_generated = models.BooleanField(default=False)
    # Existing rows predate timestamps, so these remain nullable until trusted
    # historical values are available.
    created_at = models.DateTimeField(null=True, blank=True, editable=False)
    updated_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['exam', 'order'],
                name='uniq_question_order_per_exam',
            ),
        ]
        indexes = [
            models.Index(
                fields=['organization', 'visibility', 'is_active'],
                name='idx_question_org_vis_active',
            ),
        ]
        ordering = ['exam_id', 'order']

    @classmethod
    def _generate_unique_code(cls) -> str:
        while True:
            candidate = f'Q-{secrets.token_hex(4).upper()}'
            if not cls.objects.filter(code=candidate).exists():
                return candidate

    def save(self, *args, **kwargs):
        now = timezone.now()

        if self.created_at is None:
            self.created_at = now

        if self.code:
            self.code = self.code.strip().upper()[:64]
        else:
            self.code = self._generate_unique_code()

        self.updated_at = now
        super().save(*args, **kwargs)

    @property
    def latest_version(self):
        return self.versions.order_by('-version_number').first()

    @property
    def published_version(self):
        return (
            self.versions
            .filter(workflow_status=QuestionVersion.WorkflowStatus.PUBLISHED)
            .order_by('-version_number')
            .first()
        )

    def sync_from_version(self, version):
        """Mirror summary fields from the authoritative QuestionVersion (SSoT)."""
        self.question_text = version.question_text
        self.explanation = version.explanation
        self.question_type = version.question_type
        self.difficulty = version.difficulty
        self.language = version.language
        self.estimated_time_seconds = version.estimated_time_seconds
        self.valid_until = version.valid_until
        self.is_ai_generated = version.is_ai_generated
        self.category_id = version.category_id
        self.education_level_id = version.education_level_id
        self.subject_id = version.subject_id
        self.topic_id = version.topic_id
        self.subtopic_id = version.subtopic_id
        self.cognitive_level_id = version.cognitive_level_id
        self.knowledge_dimension_id = version.knowledge_dimension_id
        self.source_id = version.source_id
        self.save(
            update_fields=[
                'question_text',
                'explanation',
                'question_type',
                'difficulty',
                'language',
                'estimated_time_seconds',
                'valid_until',
                'is_ai_generated',
                'category',
                'education_level',
                'subject',
                'topic',
                'subtopic',
                'cognitive_level',
                'knowledge_dimension',
                'source',
                'updated_at',
            ]
        )

    def __str__(self):
        exam_label = self.exam.title if self.exam_id else 'Question Bank'
        return f'{exam_label} - Question {self.order}'


class QuestionBankItem(models.Model):
    bank = models.ForeignKey(
        QuestionBank,
        on_delete=models.PROTECT,
        related_name='items',
    )
    question = models.ForeignKey(
        Question,
        on_delete=models.PROTECT,
        related_name='bank_memberships',
    )
    added_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name='question_bank_items_added',
        null=True,
        blank=True,
    )
    added_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['bank', 'question'],
                name='uniq_question_in_bank',
            ),
        ]
        ordering = ['bank_id', 'question_id']


class QuestionOption(models.Model):
    question = models.ForeignKey(
        Question,
        on_delete=models.CASCADE,
        related_name='options',
    )
    option_text = models.TextField()
    match_target = models.TextField(blank=True, default='')
    media_url = models.CharField(max_length=500, blank=True)
    order = models.PositiveIntegerField()
    is_correct = models.BooleanField(default=False)
    option_score = models.DecimalField(
        max_digits=8,
        decimal_places=3,
        null=True,
        blank=True,
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['question', 'order'],
                name='uniq_option_order_per_question',
            ),
        ]
        ordering = ['question_id', 'order']

    def __str__(self):
        return f'{self.question} - Option {self.order}'


class QuestionVersion(models.Model):
    class WorkflowStatus(models.TextChoices):
        LEGACY_IMPORTED = 'LEGACY_IMPORTED', 'Legacy imported'
        DRAFT = 'DRAFT', 'Draft'
        PENDING_REVIEW = 'PENDING_REVIEW', 'Pending review'
        REVISION_REQUIRED = 'REVISION_REQUIRED', 'Revision required'
        APPROVED = 'APPROVED', 'Approved'
        PUBLISHED = 'PUBLISHED', 'Published'
        RETIRED = 'RETIRED', 'Retired'

    CANONICAL_STATUS_MAP = {
        WorkflowStatus.LEGACY_IMPORTED: 'legacy_imported',
        WorkflowStatus.DRAFT: 'draft',
        WorkflowStatus.PENDING_REVIEW: 'review',
        WorkflowStatus.REVISION_REQUIRED: 'revision_required',
        WorkflowStatus.APPROVED: 'approved',
        WorkflowStatus.PUBLISHED: 'published',
        WorkflowStatus.RETIRED: 'archived',
    }
    STATUS_QUERY_ALIASES = {
        'REVIEW': WorkflowStatus.PENDING_REVIEW,
        'ARCHIVED': WorkflowStatus.RETIRED,
    }

    question = models.ForeignKey(
        Question,
        on_delete=models.PROTECT,
        related_name='versions',
    )
    version_number = models.PositiveIntegerField()
    workflow_status = models.CharField(
        max_length=25,
        choices=WorkflowStatus.choices,
        default=WorkflowStatus.DRAFT,
    )
    question_text = models.TextField()
    media_url = models.CharField(max_length=500, blank=True)
    stimulus = models.ForeignKey(
        QuestionStimulus,
        on_delete=models.SET_NULL,
        related_name='question_versions',
        null=True,
        blank=True,
    )
    explanation = models.TextField(blank=True)
    expected_answer_text = models.TextField(blank=True)
    numerical_tolerance = models.DecimalField(
        max_digits=10,
        decimal_places=5,
        null=True,
        blank=True,
    )
    question_type = models.CharField(
        max_length=30,
        choices=Question.QuestionType.choices,
        default=Question.QuestionType.SINGLE_CHOICE,
    )
    difficulty = models.CharField(
        max_length=20,
        choices=Question.Difficulty.choices,
        blank=True,
        default='',
    )
    language = models.CharField(max_length=10, default='id')
    estimated_time_seconds = models.PositiveIntegerField(null=True, blank=True)
    valid_until = models.DateField(null=True, blank=True)
    revision_reason = models.TextField(blank=True)
    is_ai_generated = models.BooleanField(default=False)

    category = models.ForeignKey(
        AssessmentCategory,
        on_delete=models.SET_NULL,
        related_name='question_versions',
        null=True,
        blank=True,
    )
    education_level = models.ForeignKey(
        EducationLevel,
        on_delete=models.SET_NULL,
        related_name='question_versions',
        null=True,
        blank=True,
    )
    subject = models.ForeignKey(
        Subject,
        on_delete=models.SET_NULL,
        related_name='question_versions',
        null=True,
        blank=True,
    )
    topic = models.ForeignKey(
        Topic,
        on_delete=models.SET_NULL,
        related_name='question_versions',
        null=True,
        blank=True,
    )
    subtopic = models.ForeignKey(
        Subtopic,
        on_delete=models.SET_NULL,
        related_name='question_versions',
        null=True,
        blank=True,
    )
    cognitive_level = models.ForeignKey(
        CognitiveLevel,
        on_delete=models.SET_NULL,
        related_name='question_versions',
        null=True,
        blank=True,
    )
    knowledge_dimension = models.ForeignKey(
        KnowledgeDimension,
        on_delete=models.SET_NULL,
        related_name='question_versions',
        null=True,
        blank=True,
    )
    source = models.ForeignKey(
        QuestionSource,
        on_delete=models.SET_NULL,
        related_name='question_versions',
        null=True,
        blank=True,
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name='authored_question_versions',
        null=True,
        blank=True,
    )
    competencies = models.ManyToManyField(
        Competency,
        blank=True,
        related_name='question_versions',
    )
    learning_objectives = models.ManyToManyField(
        LearningObjective,
        blank=True,
        related_name='question_versions',
    )
    learning_indicators = models.ManyToManyField(
        LearningIndicator,
        blank=True,
        related_name='question_versions',
    )
    tags = models.ManyToManyField(Tag, blank=True, related_name='question_versions')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    published_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['question_id', 'version_number']
        indexes = [
            models.Index(
                fields=['workflow_status', '-created_at'],
                name='idx_qv_status_created',
            ),
            models.Index(
                fields=['is_ai_generated', 'workflow_status'],
                name='idx_qv_ai_status',
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['question', 'version_number'],
                name='uniq_question_version_number',
            ),
        ]

    @property
    def canonical_status(self) -> str:
        return self.CANONICAL_STATUS_MAP.get(self.workflow_status, self.workflow_status.lower())

    def __str__(self):
        return f'Question {self.question_id} v{self.version_number}'


class QuestionVersionOption(models.Model):
    version = models.ForeignKey(
        QuestionVersion,
        on_delete=models.PROTECT,
        related_name='options',
    )
    option_text = models.TextField()
    match_target = models.TextField(blank=True, default='')
    media_url = models.CharField(max_length=500, blank=True)
    order = models.PositiveIntegerField()
    is_correct = models.BooleanField(default=False)
    option_score = models.DecimalField(
        max_digits=8,
        decimal_places=3,
        null=True,
        blank=True,
    )

    class Meta:
        ordering = ['version_id', 'order']
        constraints = [
            models.UniqueConstraint(
                fields=['version', 'order'],
                name='uniq_version_option_order',
            ),
        ]

    def __str__(self):
        return f'{self.version} - Option {self.order}'


class QuestionReview(models.Model):
    class Decision(models.TextChoices):
        COMMENTED = 'COMMENTED', 'Commented'
        REVISION_REQUIRED = 'REVISION_REQUIRED', 'Revision required'
        APPROVED = 'APPROVED', 'Approved'
        REJECTED = 'REJECTED', 'Rejected'

    version = models.ForeignKey(
        QuestionVersion,
        on_delete=models.PROTECT,
        related_name='reviews',
    )
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='question_reviews',
    )
    decision = models.CharField(max_length=25, choices=Decision.choices)
    comments = models.TextField(blank=True)
    content_accuracy_score = models.PositiveSmallIntegerField(null=True, blank=True)
    answer_key_accuracy_score = models.PositiveSmallIntegerField(null=True, blank=True)
    academic_relevance_score = models.PositiveSmallIntegerField(null=True, blank=True)
    language_clarity_score = models.PositiveSmallIntegerField(null=True, blank=True)
    ambiguity_score = models.PositiveSmallIntegerField(null=True, blank=True)
    difficulty_appropriateness_score = models.PositiveSmallIntegerField(null=True, blank=True)
    reference_verified = models.BooleanField(default=False)
    reviewed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-reviewed_at']


class QuestionStatusHistory(models.Model):
    version = models.ForeignKey(
        QuestionVersion,
        on_delete=models.PROTECT,
        related_name='status_history',
    )
    from_status = models.CharField(max_length=25, blank=True)
    to_status = models.CharField(max_length=25)
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='question_status_changes',
        null=True,
        blank=True,
    )
    comment = models.TextField(blank=True)
    changed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-changed_at']


class QuestionAuditLog(models.Model):
    class Action(models.TextChoices):
        CREATED = 'CREATED', 'Created'
        UPDATED = 'UPDATED', 'Updated'
        REVIEWED = 'REVIEWED', 'Reviewed'
        STATUS_CHANGED = 'STATUS_CHANGED', 'Status changed'
        PUBLISHED = 'PUBLISHED', 'Published'
        RETIRED = 'RETIRED', 'Retired'
        IMPORTED = 'IMPORTED', 'Imported'
        ISSUE_REPORTED = 'ISSUE_REPORTED', 'Issue reported'
        ISSUE_RESOLVED = 'ISSUE_RESOLVED', 'Issue resolved'

    question = models.ForeignKey(
        Question,
        on_delete=models.PROTECT,
        related_name='audit_logs',
    )
    version = models.ForeignKey(
        QuestionVersion,
        on_delete=models.PROTECT,
        related_name='audit_logs',
        null=True,
        blank=True,
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='question_audit_logs',
        null=True,
        blank=True,
    )
    action = models.CharField(max_length=25, choices=Action.choices)
    details = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']


class AIGenerationRun(models.Model):
    """A traceable batch of questions generated by an external AI provider."""

    class Provider(models.TextChoices):
        GOOGLE_AI_STUDIO = 'GOOGLE_AI_STUDIO', 'Google AI Studio'
        OTHER = 'OTHER', 'Other'

    class Status(models.TextChoices):
        PENDING = 'PENDING', 'Pending'
        RUNNING = 'RUNNING', 'Running'
        COMPLETED = 'COMPLETED', 'Completed'
        FAILED = 'FAILED', 'Failed'
        CANCELLED = 'CANCELLED', 'Cancelled'

    provider = models.CharField(
        max_length=30,
        choices=Provider.choices,
        default=Provider.GOOGLE_AI_STUDIO,
    )
    model_name = models.CharField(max_length=100, blank=True)
    prompt_template_version = models.CharField(max_length=50, blank=True)
    prompt_text = models.TextField(blank=True)
    input_context = models.JSONField(default=dict, blank=True)
    request_payload = models.JSONField(default=dict, blank=True)
    response_payload = models.JSONField(default=dict, blank=True)
    provider_request_id = models.CharField(max_length=200, blank=True)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
    )
    candidate_count = models.PositiveIntegerField(default=0)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name='ai_generation_runs',
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    error_message = models.TextField(blank=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.provider} generation #{self.pk}'


class AIGenerationCandidate(models.Model):
    """One normalized or rejected question candidate from an AI run."""

    class Status(models.TextChoices):
        GENERATED = 'GENERATED', 'Generated'
        VALIDATED = 'VALIDATED', 'Validated'
        IMPORTED = 'IMPORTED', 'Imported as draft'
        REJECTED = 'REJECTED', 'Rejected'

    generation_run = models.ForeignKey(
        AIGenerationRun,
        on_delete=models.PROTECT,
        related_name='candidates',
    )
    candidate_number = models.PositiveIntegerField()
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.GENERATED,
    )
    raw_payload = models.JSONField(default=dict, blank=True)
    normalized_payload = models.JSONField(default=dict, blank=True)
    validation_errors = models.JSONField(default=list, blank=True)
    question_version = models.ForeignKey(
        QuestionVersion,
        on_delete=models.SET_NULL,
        related_name='ai_generation_candidates',
        null=True,
        blank=True,
    )
    imported_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['generation_run_id', 'candidate_number']
        constraints = [
            models.UniqueConstraint(
                fields=['generation_run', 'candidate_number'],
                name='uniq_ai_candidate_per_generation_run',
            ),
        ]

    def __str__(self):
        return f'{self.generation_run} candidate #{self.candidate_number}'


class QuestionIssueReport(models.Model):
    """Participant or staff report flagging a problematic question version/snapshot."""

    class IssueType(models.TextChoices):
        TYPO = 'TYPO', 'Typo / Kesalahan Bahasa'
        WRONG_KEY = 'WRONG_KEY', 'Kunci Jawaban Salah'
        AMBIGUOUS = 'AMBIGUOUS', 'Soal / Opsi Ambigu'
        EXPLANATION_ERROR = 'EXPLANATION_ERROR', 'Pembahasan Keliru'
        MEDIA_BROKEN = 'MEDIA_BROKEN', 'Gambar / Media Rusak'
        SOURCE_COPYRIGHT = 'SOURCE_COPYRIGHT', 'Sumber / Hak Cipta'
        OTHER = 'OTHER', 'Lainnya'

    class ReportStatus(models.TextChoices):
        OPEN = 'OPEN', 'Open'
        IN_REVIEW = 'IN_REVIEW', 'In Review'
        RESOLVED = 'RESOLVED', 'Resolved'
        DISMISSED = 'DISMISSED', 'Dismissed'

    question = models.ForeignKey(
        Question,
        on_delete=models.PROTECT,
        related_name='issue_reports',
    )
    question_version = models.ForeignKey(
        QuestionVersion,
        on_delete=models.PROTECT,
        related_name='issue_reports',
    )
    assessment_item = models.ForeignKey(
        'exams.AssessmentItemSnapshot',
        on_delete=models.SET_NULL,
        related_name='issue_reports',
        null=True,
        blank=True,
    )
    attempt = models.ForeignKey(
        'attempts.Attempt',
        on_delete=models.SET_NULL,
        related_name='issue_reports',
        null=True,
        blank=True,
    )
    reported_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name='reported_question_issues',
        null=True,
        blank=True,
    )
    issue_type = models.CharField(
        max_length=30,
        choices=IssueType.choices,
    )
    description = models.TextField()
    report_status = models.CharField(
        max_length=20,
        choices=ReportStatus.choices,
        default=ReportStatus.OPEN,
    )
    resolution_notes = models.TextField(blank=True, default='')
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name='resolved_question_issues',
        null=True,
        blank=True,
    )
    resolved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at', '-id']
        indexes = [
            models.Index(
                fields=['report_status', '-created_at'],
                name='idx_qissue_status_created',
            ),
            models.Index(
                fields=['question_version', 'report_status'],
                name='idx_qissue_qv_status',
            ),
            models.Index(
                fields=['reported_by', '-created_at'],
                name='idx_qissue_reporter',
            ),
        ]

    def __str__(self):
        return f'Issue #{self.pk} ({self.issue_type} - {self.report_status})'


class QuestionAsset(models.Model):
    """Multi-media attachment (image, audio listening, PDF document) for stimuli or question versions."""

    class AssetType(models.TextChoices):
        IMAGE = 'IMAGE', 'Gambar'
        AUDIO = 'AUDIO', 'Audio / Listening'
        DOCUMENT = 'DOCUMENT', 'Dokumen / PDF'

    organization = models.ForeignKey(
        'organizations.Organization',
        on_delete=models.SET_NULL,
        related_name='question_assets',
        null=True,
        blank=True,
    )
    visibility = models.CharField(
        max_length=20,
        choices=ContentVisibility.choices,
        default=ContentVisibility.PLATFORM_PUBLIC,
    )
    stimulus = models.ForeignKey(
        QuestionStimulus,
        on_delete=models.CASCADE,
        related_name='assets',
        null=True,
        blank=True,
    )
    question_version = models.ForeignKey(
        QuestionVersion,
        on_delete=models.CASCADE,
        related_name='assets',
        null=True,
        blank=True,
    )
    asset_type = models.CharField(
        max_length=20,
        choices=AssetType.choices,
    )
    title = models.CharField(max_length=200, blank=True, default='')
    file_url = models.CharField(max_length=500)
    storage_path = models.CharField(max_length=500, blank=True, default='')
    mime_type = models.CharField(max_length=100, blank=True, default='')
    file_size_bytes = models.PositiveBigIntegerField(default=0)
    duration_seconds = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text='Durasi audio dalam detik (opsional untuk asset AUDIO).',
    )
    max_plays = models.PositiveSmallIntegerField(
        default=0,
        help_text='0 = tidak dibatasi; >0 membatasi berapa kali audio boleh diputar dalam 1 attempt.',
    )
    display_order = models.PositiveIntegerField(default=1)
    rights_owner = models.CharField(max_length=200, blank=True, default='')
    license_type = models.CharField(max_length=100, blank=True, default='')
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name='uploaded_question_assets',
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['display_order', 'id']
        indexes = [
            models.Index(
                fields=['question_version', 'display_order'],
                name='idx_qasset_qv_order',
            ),
            models.Index(
                fields=['stimulus', 'display_order'],
                name='idx_qasset_stim_order',
            ),
            models.Index(
                fields=['organization', 'asset_type'],
                name='idx_qasset_org_type',
            ),
        ]

    def __str__(self):
        label = self.title or self.asset_type
        return f'Asset #{self.pk} ({self.asset_type}: {label})'
