from django.contrib import admin

from .models import InternalCertificate, TrainingEnrollment, TrainingModule, TrainingProgram


@admin.register(TrainingProgram)
class TrainingProgramAdmin(admin.ModelAdmin):
    list_display = (
        'code',
        'title',
        'organization',
        'category_label',
        'level_label',
        'status',
        'passing_percentage',
        'created_at',
    )
    list_filter = ('status', 'organization')
    search_fields = ('code', 'title', 'category_label', 'organization__name')
    filter_horizontal = ('target_competencies',)


@admin.register(TrainingModule)
class TrainingModuleAdmin(admin.ModelAdmin):
    list_display = (
        'program',
        'module_order',
        'title',
        'module_type',
        'exam',
        'min_passing_percentage',
        'is_required',
    )
    list_filter = ('module_type', 'is_required')
    search_fields = ('title', 'program__code', 'program__title')


@admin.register(TrainingEnrollment)
class TrainingEnrollmentAdmin(admin.ModelAdmin):
    list_display = (
        'program',
        'user',
        'class_group',
        'status',
        'participant_level',
        'enrolled_at',
        'completed_at',
    )
    list_filter = ('status', 'organization', 'program')
    search_fields = ('user__username', 'user__email', 'program__code', 'program__title')


@admin.register(InternalCertificate)
class InternalCertificateAdmin(admin.ModelAdmin):
    list_display = (
        'certificate_code',
        'recipient_name',
        'program_code',
        'organization',
        'status',
        'post_test_percentage',
        'learning_gain_delta',
        'issued_at',
    )
    list_filter = ('status', 'organization')
    search_fields = ('certificate_code', 'recipient_name', 'program_code', 'program_title')
    readonly_fields = ('certificate_code', 'issued_at', 'revoked_at')
