from django.contrib import admin

from .models import (
    AIGenerationCandidate,
    AIGenerationRun,
    AssessmentCategory,
    CognitiveFramework,
    CognitiveLevel,
    Competency,
    KnowledgeDimension,
    LearningIndicator,
    LearningObjective,
    Question,
    QuestionAuditLog,
    QuestionBank,
    QuestionBankItem,
    QuestionOption,
    QuestionReview,
    QuestionSource,
    QuestionStatusHistory,
    QuestionStimulus,
    QuestionVersion,
    QuestionVersionOption,
    Subject,
    Subtopic,
    Tag,
    Topic,
)


@admin.register(AIGenerationRun)
class AIGenerationRunAdmin(admin.ModelAdmin):
    list_display = (
        'id',
        'provider',
        'model_name',
        'status',
        'candidate_count',
        'created_by',
        'created_at',
        'completed_at',
    )
    list_filter = ('provider', 'status')
    search_fields = ('model_name', 'provider_request_id', 'error_message')
    autocomplete_fields = ('created_by',)
    readonly_fields = ('created_at', 'completed_at')


@admin.register(AIGenerationCandidate)
class AIGenerationCandidateAdmin(admin.ModelAdmin):
    list_display = (
        'generation_run',
        'candidate_number',
        'status',
        'question_version',
        'imported_at',
    )
    list_filter = ('status', 'generation_run__provider')
    search_fields = (
        'generation_run__model_name',
        'question_version__question_text',
    )
    autocomplete_fields = ('generation_run', 'question_version')
    readonly_fields = (
        'created_at',
        'updated_at',
        'imported_at',
        'raw_payload',
        'normalized_payload',
        'validation_errors',
    )


@admin.register(QuestionOption)
class QuestionOptionAdmin(admin.ModelAdmin):
    list_display = ('id', 'question', 'order', 'is_correct')
    list_filter = ('is_correct',)
    search_fields = ('option_text', 'question__question_text')


class QuestionOptionInline(admin.TabularInline):
    model = QuestionOption
    extra = 0


@admin.register(Question)
class QuestionAdmin(admin.ModelAdmin):
    list_display = (
        'id',
        'exam',
        'order',
        'question_type',
        'difficulty',
        'is_ai_generated',
        'is_active',
    )
    list_filter = (
        'is_active',
        'question_type',
        'difficulty',
        'is_ai_generated',
        'category',
        'subject',
    )
    search_fields = ('question_text', 'exam__title')
    autocomplete_fields = (
        'exam',
        'category',
        'subject',
        'topic',
        'subtopic',
        'cognitive_level',
        'knowledge_dimension',
        'source',
        'author',
    )
    filter_horizontal = (
        'competencies',
        'learning_objectives',
        'learning_indicators',
        'tags',
    )
    inlines = (QuestionOptionInline,)


@admin.register(QuestionBank)
class QuestionBankAdmin(admin.ModelAdmin):
    list_display = ('code', 'name', 'owner', 'is_active', 'created_at')
    list_filter = ('is_active',)
    search_fields = ('code', 'name')
    autocomplete_fields = ('owner',)
    filter_horizontal = ('categories',)


@admin.register(QuestionBankItem)
class QuestionBankItemAdmin(admin.ModelAdmin):
    list_display = ('bank', 'question', 'added_by', 'added_at')
    list_filter = ('bank',)
    search_fields = ('bank__name', 'question__question_text')
    autocomplete_fields = ('bank', 'question', 'added_by')


class QuestionVersionOptionInline(admin.TabularInline):
    model = QuestionVersionOption
    extra = 0


@admin.register(QuestionVersion)
class QuestionVersionAdmin(admin.ModelAdmin):
    list_display = (
        'question',
        'version_number',
        'workflow_status',
        'question_type',
        'difficulty',
        'is_ai_generated',
        'created_at',
    )
    list_filter = (
        'workflow_status',
        'question_type',
        'difficulty',
        'is_ai_generated',
    )
    search_fields = ('question_text', 'question__question_text')
    autocomplete_fields = ('question', 'author', 'category', 'subject', 'topic', 'subtopic', 'source')
    filter_horizontal = ('competencies', 'learning_objectives', 'learning_indicators', 'tags')
    inlines = (QuestionVersionOptionInline,)


@admin.register(QuestionVersionOption)
class QuestionVersionOptionAdmin(admin.ModelAdmin):
    list_display = ('version', 'order', 'is_correct')
    list_filter = ('is_correct',)
    search_fields = ('option_text', 'version__question_text')
    autocomplete_fields = ('version',)
    readonly_fields = ('version', 'option_text', 'order', 'is_correct')


@admin.register(QuestionReview)
class QuestionReviewAdmin(admin.ModelAdmin):
    list_display = ('version', 'reviewer', 'decision', 'reference_verified', 'reviewed_at')
    list_filter = ('decision', 'reference_verified')
    search_fields = ('version__question_text', 'comments')
    autocomplete_fields = ('version', 'reviewer')


@admin.register(QuestionStatusHistory)
class QuestionStatusHistoryAdmin(admin.ModelAdmin):
    list_display = ('version', 'from_status', 'to_status', 'changed_by', 'changed_at')
    list_filter = ('from_status', 'to_status')
    search_fields = ('version__question_text', 'comment')
    autocomplete_fields = ('version', 'changed_by')
    readonly_fields = ('changed_at',)


@admin.register(QuestionAuditLog)
class QuestionAuditLogAdmin(admin.ModelAdmin):
    list_display = ('question', 'version', 'action', 'actor', 'created_at')
    list_filter = ('action',)
    search_fields = ('question__question_text', 'details')
    autocomplete_fields = ('question', 'version', 'actor')
    readonly_fields = ('created_at',)


@admin.register(AssessmentCategory)
class AssessmentCategoryAdmin(admin.ModelAdmin):
    list_display = ('code', 'name', 'is_active')
    list_filter = ('is_active',)
    search_fields = ('code', 'name')


@admin.register(Subject)
class SubjectAdmin(admin.ModelAdmin):
    list_display = ('code', 'name', 'is_active')
    list_filter = ('is_active',)
    search_fields = ('code', 'name')
    filter_horizontal = ('categories',)


@admin.register(Topic)
class TopicAdmin(admin.ModelAdmin):
    list_display = ('code', 'name', 'subject', 'is_active')
    list_filter = ('is_active', 'subject')
    search_fields = ('code', 'name')
    autocomplete_fields = ('subject',)


@admin.register(Subtopic)
class SubtopicAdmin(admin.ModelAdmin):
    list_display = ('code', 'name', 'topic', 'is_active')
    list_filter = ('is_active', 'topic__subject')
    search_fields = ('code', 'name')
    autocomplete_fields = ('topic',)


@admin.register(Competency)
class CompetencyAdmin(admin.ModelAdmin):
    list_display = ('code', 'name', 'is_active')
    list_filter = ('is_active',)
    search_fields = ('code', 'name')


@admin.register(LearningObjective)
class LearningObjectiveAdmin(admin.ModelAdmin):
    list_display = ('code', 'name', 'is_active')
    list_filter = ('is_active',)
    search_fields = ('code', 'name')


@admin.register(LearningIndicator)
class LearningIndicatorAdmin(admin.ModelAdmin):
    list_display = ('code', 'name', 'objective', 'is_active')
    list_filter = ('is_active', 'objective')
    search_fields = ('code', 'name')
    autocomplete_fields = ('objective',)


@admin.register(CognitiveFramework)
class CognitiveFrameworkAdmin(admin.ModelAdmin):
    list_display = ('code', 'name', 'is_active')
    list_filter = ('is_active',)
    search_fields = ('code', 'name')


@admin.register(CognitiveLevel)
class CognitiveLevelAdmin(admin.ModelAdmin):
    list_display = ('framework', 'code', 'name', 'order', 'is_active')
    list_filter = ('is_active', 'framework')
    search_fields = ('code', 'name')
    autocomplete_fields = ('framework',)


@admin.register(KnowledgeDimension)
class KnowledgeDimensionAdmin(admin.ModelAdmin):
    list_display = ('code', 'name', 'is_active')
    list_filter = ('is_active',)
    search_fields = ('code', 'name')


@admin.register(QuestionSource)
class QuestionSourceAdmin(admin.ModelAdmin):
    list_display = ('name', 'source_type', 'created_at')
    list_filter = ('source_type',)
    search_fields = ('name', 'citation')


@admin.register(Tag)
class TagAdmin(admin.ModelAdmin):
    list_display = ('name', 'slug')
    search_fields = ('name', 'slug')


@admin.register(QuestionStimulus)
class QuestionStimulusAdmin(admin.ModelAdmin):
    list_display = ('id', 'title', 'source', 'created_by', 'created_at')
    search_fields = ('title', 'content')
    autocomplete_fields = ('source', 'created_by')
