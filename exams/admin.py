from django.contrib import admin

from .models import (
    AssessmentBlueprint,
    AssessmentItemSnapshot,
    AssessmentOptionSnapshot,
    AssessmentRevision,
    AssessmentSectionSnapshot,
    AssessmentStimulusSnapshot,
    BlueprintRule,
    Exam,
    ExamEnrollment,
    ExamSession,
)


@admin.register(Exam)
class ExamAdmin(admin.ModelAdmin):
    list_display = (
        'title',
        'category',
        'education_level',
        'exam_type',
        'assessment_status',
        'duration',
        'is_free',
        'is_active',
        'passing_score',
    )
    list_filter = (
        'is_active',
        'is_free',
        'assessment_status',
        'market_category',
        'education_level',
        'exam_type',
        'category',
    )
    search_fields = ('title', 'description')
    autocomplete_fields = ('category', 'market_category', 'education_level', 'exam_type')


@admin.register(ExamEnrollment)
class ExamEnrollmentAdmin(admin.ModelAdmin):
    list_display = ('exam', 'user', 'status', 'enrolled_at', 'expires_at')
    list_filter = ('status', 'exam')
    search_fields = ('exam__title', 'user__username')
    autocomplete_fields = ('exam', 'user')


@admin.register(ExamSession)
class ExamSessionAdmin(admin.ModelAdmin):
    list_display = (
        'code',
        'title',
        'exam',
        'session_status',
        'starts_at',
        'ends_at',
        'max_participants',
    )
    list_filter = ('session_status', 'exam')
    search_fields = ('code', 'title', 'exam__title')
    autocomplete_fields = ('exam', 'created_by')
    readonly_fields = ('created_at', 'updated_at')


@admin.register(AssessmentSectionSnapshot)
class AssessmentSectionSnapshotAdmin(admin.ModelAdmin):
    list_display = (
        'revision',
        'section_order',
        'code',
        'name',
        'passing_score',
        'scoring_method',
        'penalty_per_wrong',
    )
    list_filter = ('scoring_method', 'revision__exam')
    search_fields = ('code', 'name')


@admin.register(AssessmentStimulusSnapshot)
class AssessmentStimulusSnapshotAdmin(admin.ModelAdmin):
    list_display = ('revision', 'title_snapshot', 'frozen_at')
    search_fields = ('title_snapshot', 'content_snapshot')


class AssessmentOptionSnapshotInline(admin.TabularInline):
    model = AssessmentOptionSnapshot
    extra = 0
    readonly_fields = (
        'source_option',
        'option_text_snapshot',
        'option_order',
        'is_correct_snapshot',
    )


@admin.register(AssessmentItemSnapshot)
class AssessmentItemSnapshotAdmin(admin.ModelAdmin):
    list_display = (
        'revision',
        'question_order',
        'question_type_snapshot',
        'question_version',
        'weight',
        'frozen_at',
    )
    list_filter = ('revision__exam', 'question_type_snapshot')
    search_fields = ('question_text_snapshot',)
    autocomplete_fields = ('revision', 'question_version')
    readonly_fields = (
        'question_type_snapshot',
        'question_text_snapshot',
        'explanation_snapshot',
        'frozen_at',
    )
    inlines = (AssessmentOptionSnapshotInline,)

    def has_change_permission(self, request, obj=None):
        if obj is not None and obj.revision.is_frozen:
            return False
        return super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        if obj is not None and obj.revision.is_frozen:
            return False
        return super().has_delete_permission(request, obj)


@admin.register(AssessmentOptionSnapshot)
class AssessmentOptionSnapshotAdmin(admin.ModelAdmin):
    list_display = ('item', 'option_order', 'source_option', 'is_correct_snapshot')
    list_filter = ('is_correct_snapshot',)
    search_fields = ('option_text_snapshot',)
    autocomplete_fields = ('item', 'source_option')
    readonly_fields = (
        'item',
        'source_option',
        'option_text_snapshot',
        'option_order',
        'is_correct_snapshot',
    )

    def has_change_permission(self, request, obj=None):
        if obj is not None and obj.item.revision.is_frozen:
            return False
        return super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        if obj is not None and obj.item.revision.is_frozen:
            return False
        return super().has_delete_permission(request, obj)


@admin.register(AssessmentRevision)
class AssessmentRevisionAdmin(admin.ModelAdmin):
    list_display = ('exam', 'revision_number', 'status', 'created_by', 'created_at', 'published_at')
    list_filter = ('status', 'exam')
    search_fields = ('exam__title',)
    autocomplete_fields = ('exam', 'blueprint', 'created_by')
    readonly_fields = ('created_at',)


@admin.register(AssessmentBlueprint)
class AssessmentBlueprintAdmin(admin.ModelAdmin):
    list_display = (
        'code',
        'name',
        'version_label',
        'category',
        'created_by',
        'is_active',
        'created_at',
    )
    list_filter = ('is_active', 'category')
    search_fields = ('code', 'name', 'version_label', 'regulation_reference')
    autocomplete_fields = ('category', 'created_by')


@admin.register(BlueprintRule)
class BlueprintRuleAdmin(admin.ModelAdmin):
    list_display = (
        'blueprint',
        'section_code',
        'subject',
        'topic',
        'cognitive_level',
        'difficulty_code',
        'quantity',
        'weight',
    )
    list_filter = ('blueprint', 'section_code', 'difficulty_code', 'selection_strategy')
    search_fields = ('blueprint__name', 'section_code', 'subject__name', 'topic__name')
    autocomplete_fields = ('blueprint', 'subject', 'topic', 'competency', 'cognitive_level')
