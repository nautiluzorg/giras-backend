from django.contrib import admin

from .models import (
    ClassGroup,
    ClassGroupMember,
    Organization,
    OrganizationBranch,
    OrganizationMember,
)


@admin.register(Organization)
class OrganizationAdmin(admin.ModelAdmin):
    list_display = ('code', 'name', 'org_type', 'city', 'is_active', 'created_at')
    list_filter = ('org_type', 'is_active')
    search_fields = ('code', 'slug', 'name', 'email', 'city')
    filter_horizontal = ('education_levels',)


@admin.register(OrganizationBranch)
class OrganizationBranchAdmin(admin.ModelAdmin):
    list_display = ('code', 'name', 'organization', 'city', 'is_active')
    list_filter = ('is_active', 'organization')
    search_fields = ('code', 'name', 'city', 'organization__code', 'organization__name')


@admin.register(OrganizationMember)
class OrganizationMemberAdmin(admin.ModelAdmin):
    list_display = ('organization', 'user', 'role', 'branch', 'member_code', 'is_active', 'joined_at')
    list_filter = ('role', 'is_active', 'organization')
    search_fields = ('user__username', 'user__email', 'member_code', 'organization__code')
    raw_id_fields = ('user',)


@admin.register(ClassGroup)
class ClassGroupAdmin(admin.ModelAdmin):
    list_display = ('code', 'name', 'organization', 'branch', 'academic_year', 'group_type', 'is_active')
    list_filter = ('group_type', 'is_active', 'organization', 'academic_year')
    search_fields = ('code', 'name', 'academic_year', 'organization__code')
    raw_id_fields = ('homeroom_teacher',)


@admin.register(ClassGroupMember)
class ClassGroupMemberAdmin(admin.ModelAdmin):
    list_display = ('class_group', 'member', 'is_active', 'enrolled_at')
    list_filter = ('is_active', 'class_group__organization')
    search_fields = ('class_group__code', 'member__user__username', 'member__member_code')
