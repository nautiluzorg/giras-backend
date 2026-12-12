from django.contrib import admin

from .models import (
    AssessmentInvitation,
    CandidateApplication,
    JobRequisition,
    RecruitmentStage,
    RequisitionCompetencyTarget,
)


@admin.register(JobRequisition)
class JobRequisitionAdmin(admin.ModelAdmin):
    list_display = (
        'code',
        'title',
        'organization',
        'department',
        'employment_type',
        'status',
        'target_headcount',
        'created_at',
    )
    list_filter = ('status', 'employment_type', 'organization')
    search_fields = ('code', 'title', 'department', 'organization__name')
    filter_horizontal = ('target_competencies',)


@admin.register(RecruitmentStage)
class RecruitmentStageAdmin(admin.ModelAdmin):
    list_display = (
        'requisition',
        'stage_order',
        'name',
        'stage_type',
        'exam',
        'min_passing_percentage',
        'is_required',
    )
    list_filter = ('stage_type', 'is_required')
    search_fields = ('name', 'requisition__code', 'requisition__title')


@admin.register(CandidateApplication)
class CandidateApplicationAdmin(admin.ModelAdmin):
    list_display = (
        'full_name',
        'email',
        'requisition',
        'current_stage',
        'status',
        'source',
        'applied_at',
    )
    list_filter = ('status', 'organization', 'requisition')
    search_fields = ('full_name', 'email', 'candidate_code', 'requisition__code')


@admin.register(AssessmentInvitation)
class AssessmentInvitationAdmin(admin.ModelAdmin):
    list_display = (
        'application',
        'stage',
        'exam',
        'status',
        'expires_at',
        'used_count',
        'max_uses',
        'created_at',
    )
    list_filter = ('status', 'organization')
    search_fields = ('application__full_name', 'application__email', 'token')
    readonly_fields = ('token', 'used_count', 'opened_at', 'started_at', 'completed_at', 'revoked_at')


@admin.register(RequisitionCompetencyTarget)
class RequisitionCompetencyTargetAdmin(admin.ModelAdmin):
    list_display = (
        'requisition',
        'competency',
        'target_percentage',
        'weight',
        'is_mandatory',
        'updated_at',
    )
    list_filter = ('is_mandatory', 'requisition__organization')
    search_fields = ('requisition__code', 'requisition__title', 'competency__code', 'competency__name')
