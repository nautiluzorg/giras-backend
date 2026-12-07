from django.contrib import admin

from .models import ParticipantProfile


@admin.register(ParticipantProfile)
class ParticipantProfileAdmin(admin.ModelAdmin):
    list_display = (
        'user',
        'full_name',
        'target_assessment',
        'province',
        'email_verified',
        'privacy_consent_accepted_at',
    )
    list_filter = ('target_assessment', 'email_verified')
    search_fields = ('user__username', 'user__email', 'full_name', 'phone_number', 'city')
    autocomplete_fields = ('user',)
    readonly_fields = ('created_at', 'updated_at', 'email_verified_at', 'privacy_consent_accepted_at')
