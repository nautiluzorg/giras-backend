from django.contrib import admin

from .models import AuditLog, ParticipantProfile


@admin.register(ParticipantProfile)
class ParticipantProfileAdmin(admin.ModelAdmin):
    list_display = (
        'user',
        'full_name',
        'target_assessment',
        'education_level',
        'target_exam_category',
        'province',
        'email_verified',
        'privacy_consent_accepted_at',
    )
    list_filter = ('target_assessment', 'education_level', 'target_exam_category', 'email_verified')
    search_fields = ('user__username', 'user__email', 'full_name', 'phone_number', 'city')
    autocomplete_fields = ('user', 'education_level', 'target_exam_category')
    readonly_fields = ('created_at', 'updated_at', 'email_verified_at', 'privacy_consent_accepted_at')


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = (
        'id',
        'created_at',
        'action',
        'actor',
        'target_type',
        'target_id',
        'ip_address',
        'request_id',
    )
    list_filter = ('action', 'target_type', 'created_at')
    search_fields = ('target_id', 'summary', 'request_id', 'actor__username')
    readonly_fields = (
        'actor',
        'action',
        'target_type',
        'target_id',
        'summary',
        'before_data',
        'after_data',
        'ip_address',
        'request_id',
        'created_at',
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
