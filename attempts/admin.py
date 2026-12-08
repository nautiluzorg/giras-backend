from django.contrib import admin

from .models import (
    AssessmentAnalysisRun,
    Attempt,
    AttemptItemOrder,
    AttemptProctoringEvent,
    AttemptResponse,
    AttemptScore,
    AttemptSectionScore,
    DistractorStatistic,
    ItemStatistic,
    ReliabilityStatistic,
)


@admin.register(Attempt)
class AttemptAdmin(admin.ModelAdmin):
    list_display = (
        'id',
        'exam',
        'assessment_revision',
        'participant_id',
        'status',
        'violation_count',
        'started_at',
        'expires_at',
        'finished_at',
    )
    list_filter = ('status', 'exam')
    search_fields = ('id', 'participant_id')
    autocomplete_fields = ('exam', 'assessment_revision')
    readonly_fields = ('started_at', 'expires_at', 'finished_at')


@admin.register(AttemptResponse)
class AttemptResponseAdmin(admin.ModelAdmin):
    list_display = (
        'attempt',
        'item',
        'selected_option',
        'is_correct',
        'score',
        'graded_by',
        'graded_at',
        'answered_at',
    )
    list_filter = ('is_correct',)
    autocomplete_fields = ('attempt', 'item', 'selected_option', 'graded_by')
    filter_horizontal = ('selected_options',)
    readonly_fields = ('answered_at', 'submitted_at', 'graded_at')


@admin.register(AttemptScore)
class AttemptScoreAdmin(admin.ModelAdmin):
    list_display = (
        'attempt',
        'total_score',
        'max_score',
        'percentage',
        'is_passed',
        'scaled_score',
        'calculation_version',
        'calculated_at',
    )
    list_filter = ('is_passed',)
    search_fields = ('attempt__id',)
    autocomplete_fields = ('attempt',)
    readonly_fields = ('calculated_at',)


@admin.register(AttemptSectionScore)
class AttemptSectionScoreAdmin(admin.ModelAdmin):
    list_display = ('attempt', 'section', 'total_score', 'max_score', 'passing_score', 'is_passed')
    list_filter = ('is_passed', 'section__code')
    autocomplete_fields = ('attempt',)


@admin.register(AttemptItemOrder)
class AttemptItemOrderAdmin(admin.ModelAdmin):
    list_display = ('attempt', 'display_order', 'item')
    autocomplete_fields = ('attempt', 'item')


@admin.register(AssessmentAnalysisRun)
class AssessmentAnalysisRunAdmin(admin.ModelAdmin):
    list_display = ('revision', 'status', 'sample_size', 'methodology', 'created_by', 'created_at', 'completed_at')
    list_filter = ('status', 'methodology')
    search_fields = ('revision__exam__title',)
    autocomplete_fields = ('revision', 'created_by')
    filter_horizontal = ('attempts',)
    readonly_fields = ('created_at', 'completed_at')


@admin.register(ItemStatistic)
class ItemStatisticAdmin(admin.ModelAdmin):
    list_display = ('analysis_run', 'item', 'valid_responses', 'correct_responses', 'facility_index', 'point_biserial')
    autocomplete_fields = ('analysis_run', 'item')
    readonly_fields = ('calculated_at',)


@admin.register(DistractorStatistic)
class DistractorStatisticAdmin(admin.ModelAdmin):
    list_display = ('analysis_run', 'option', 'selection_count', 'selection_rate', 'is_effective')
    autocomplete_fields = ('analysis_run', 'option')
    readonly_fields = ('calculated_at',)


@admin.register(ReliabilityStatistic)
class ReliabilityStatisticAdmin(admin.ModelAdmin):
    list_display = ('analysis_run', 'method', 'coefficient', 'item_count', 'response_count', 'calculated_at')
    list_filter = ('method',)
    autocomplete_fields = ('analysis_run',)
    readonly_fields = ('calculated_at',)


@admin.register(AttemptProctoringEvent)
class AttemptProctoringEventAdmin(admin.ModelAdmin):
    list_display = (
        'attempt',
        'event_type',
        'is_violation',
        'client_session_id',
        'ip_address',
        'occurred_at',
    )
    list_filter = ('event_type', 'is_violation', 'occurred_at')
    search_fields = ('attempt__id', 'client_session_id', 'ip_address')
    autocomplete_fields = ('attempt',)
    readonly_fields = ('occurred_at',)
