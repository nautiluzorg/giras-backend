from django.contrib.auth import get_user_model
from rest_framework import serializers

from questions.models import EducationLevel

from .models import (
    ClassGroup,
    ClassGroupMember,
    Organization,
    OrganizationBranch,
    OrganizationMember,
)

User = get_user_model()


class OrganizationSerializer(serializers.ModelSerializer):
    org_type_label = serializers.CharField(source='get_org_type_display', read_only=True)
    education_levels = serializers.PrimaryKeyRelatedField(
        many=True,
        queryset=EducationLevel.objects.all(),
        required=False,
    )
    my_role = serializers.SerializerMethodField()
    member_count = serializers.SerializerMethodField()
    branch_count = serializers.SerializerMethodField()
    class_count = serializers.SerializerMethodField()

    class Meta:
        model = Organization
        fields = [
            'id',
            'code',
            'slug',
            'name',
            'org_type',
            'org_type_label',
            'education_levels',
            'email',
            'phone',
            'city',
            'province',
            'address',
            'is_active',
            'settings',
            'my_role',
            'member_count',
            'branch_count',
            'class_count',
            'created_at',
            'updated_at',
        ]
        read_only_fields = [
            'id',
            'org_type_label',
            'my_role',
            'member_count',
            'branch_count',
            'class_count',
            'created_at',
            'updated_at',
        ]

    def get_my_role(self, obj: Organization) -> str | None:
        request = self.context.get('request')
        user = getattr(request, 'user', None)
        if not user or not user.is_authenticated:
            return None
        role_map = self.context.get('my_role_map')
        if role_map is not None:
            return role_map.get(obj.id)
        membership = obj.members.filter(user=user, is_active=True).only('role').first()
        return membership.role if membership else None

    def get_member_count(self, obj: Organization) -> int:
        annotated = getattr(obj, 'active_member_count', None)
        if annotated is not None:
            return annotated
        return obj.members.filter(is_active=True).count()

    def get_branch_count(self, obj: Organization) -> int:
        annotated = getattr(obj, 'active_branch_count', None)
        if annotated is not None:
            return annotated
        return obj.branches.filter(is_active=True).count()

    def get_class_count(self, obj: Organization) -> int:
        annotated = getattr(obj, 'active_class_count', None)
        if annotated is not None:
            return annotated
        return obj.class_groups.filter(is_active=True).count()


class OrganizationCreateSerializer(serializers.Serializer):
    code = serializers.CharField(max_length=50)
    slug = serializers.SlugField(max_length=120, required=False, allow_blank=True, default='')
    name = serializers.CharField(max_length=200)
    org_type = serializers.ChoiceField(
        choices=Organization.OrgType.choices,
        default=Organization.OrgType.SCHOOL,
    )
    education_levels = serializers.PrimaryKeyRelatedField(
        many=True,
        queryset=EducationLevel.objects.all(),
        required=False,
    )
    email = serializers.EmailField(required=False, allow_blank=True, default='')
    phone = serializers.CharField(max_length=40, required=False, allow_blank=True, default='')
    city = serializers.CharField(max_length=100, required=False, allow_blank=True, default='')
    province = serializers.CharField(max_length=100, required=False, allow_blank=True, default='')
    address = serializers.CharField(required=False, allow_blank=True, default='')
    settings = serializers.JSONField(required=False, default=dict)
    owner_user_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)

    def validate_code(self, value: str) -> str:
        normalized = value.strip().upper()
        if Organization.objects.filter(code__iexact=normalized).exists():
            raise serializers.ValidationError('Kode organisasi sudah digunakan.')
        return normalized


class OrganizationBranchSerializer(serializers.ModelSerializer):
    class Meta:
        model = OrganizationBranch
        fields = [
            'id',
            'organization',
            'code',
            'name',
            'city',
            'address',
            'is_active',
            'created_at',
            'updated_at',
        ]
        read_only_fields = ['id', 'organization', 'created_at', 'updated_at']


class OrganizationMemberSerializer(serializers.ModelSerializer):
    username = serializers.CharField(source='user.username', read_only=True)
    email = serializers.EmailField(source='user.email', read_only=True)
    full_name = serializers.SerializerMethodField()
    role_label = serializers.CharField(source='get_role_display', read_only=True)
    branch_code = serializers.CharField(source='branch.code', read_only=True, default=None)
    branch_name = serializers.CharField(source='branch.name', read_only=True, default=None)

    class Meta:
        model = OrganizationMember
        fields = [
            'id',
            'organization',
            'user',
            'username',
            'email',
            'full_name',
            'role',
            'role_label',
            'branch',
            'branch_code',
            'branch_name',
            'member_code',
            'is_active',
            'joined_at',
            'updated_at',
        ]
        read_only_fields = [
            'id',
            'organization',
            'user',
            'username',
            'email',
            'full_name',
            'role_label',
            'branch_code',
            'branch_name',
            'joined_at',
            'updated_at',
        ]

    def get_full_name(self, obj: OrganizationMember) -> str:
        profile = getattr(obj.user, 'profile', None)
        if profile and profile.full_name:
            return profile.full_name
        full = obj.user.get_full_name().strip()
        return full or obj.user.username


class OrganizationMemberCreateSerializer(serializers.Serializer):
    user_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    username = serializers.CharField(max_length=150, required=False, allow_blank=True, default='')
    email = serializers.EmailField(required=False, allow_blank=True, default='')
    role = serializers.ChoiceField(
        choices=OrganizationMember.Role.choices,
        default=OrganizationMember.Role.STUDENT,
    )
    branch_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    member_code = serializers.CharField(max_length=64, required=False, allow_blank=True, default='')
    is_active = serializers.BooleanField(required=False, default=True)

    def validate(self, attrs):
        if not attrs.get('user_id') and not attrs.get('username') and not attrs.get('email'):
            raise serializers.ValidationError(
                'Sertakan salah satu dari user_id, username, atau email.'
            )
        return attrs


class OrganizationMemberUpdateSerializer(serializers.Serializer):
    role = serializers.ChoiceField(choices=OrganizationMember.Role.choices, required=False)
    branch_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    member_code = serializers.CharField(max_length=64, required=False, allow_blank=True)
    is_active = serializers.BooleanField(required=False)


class ClassGroupSerializer(serializers.ModelSerializer):
    group_type_label = serializers.CharField(source='get_group_type_display', read_only=True)
    branch_code = serializers.CharField(source='branch.code', read_only=True, default=None)
    branch_name = serializers.CharField(source='branch.name', read_only=True, default=None)
    education_level_code = serializers.CharField(
        source='education_level.code',
        read_only=True,
        default=None,
    )
    homeroom_teacher_username = serializers.CharField(
        source='homeroom_teacher.username',
        read_only=True,
        default=None,
    )
    member_count = serializers.SerializerMethodField()

    class Meta:
        model = ClassGroup
        fields = [
            'id',
            'organization',
            'branch',
            'branch_code',
            'branch_name',
            'code',
            'name',
            'academic_year',
            'group_type',
            'group_type_label',
            'education_level',
            'education_level_code',
            'homeroom_teacher',
            'homeroom_teacher_username',
            'is_active',
            'member_count',
            'created_at',
            'updated_at',
        ]
        read_only_fields = [
            'id',
            'organization',
            'branch_code',
            'branch_name',
            'group_type_label',
            'education_level_code',
            'homeroom_teacher_username',
            'member_count',
            'created_at',
            'updated_at',
        ]

    def get_member_count(self, obj: ClassGroup) -> int:
        annotated = getattr(obj, 'active_member_count', None)
        if annotated is not None:
            return annotated
        return obj.memberships.filter(is_active=True).count()


class ClassGroupMemberSerializer(serializers.ModelSerializer):
    member_detail = OrganizationMemberSerializer(source='member', read_only=True)

    class Meta:
        model = ClassGroupMember
        fields = [
            'id',
            'class_group',
            'member',
            'member_detail',
            'is_active',
            'enrolled_at',
        ]
        read_only_fields = ['id', 'class_group', 'member_detail', 'enrolled_at']


class ClassGroupMemberAddSerializer(serializers.Serializer):
    member_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    member_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        required=False,
    )

    def validate(self, attrs):
        if not attrs.get('member_id') and not attrs.get('member_ids'):
            raise serializers.ValidationError('Sertakan member_id atau member_ids.')
        return attrs


class MemberBulkImportInputSerializer(serializers.Serializer):
    file = serializers.FileField()
    default_role = serializers.ChoiceField(
        choices=OrganizationMember.Role.choices,
        required=False,
        default=OrganizationMember.Role.STUDENT,
    )
    default_class_group_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    dry_run = serializers.BooleanField(required=False, default=False)


class MemberBulkImportAccountSerializer(serializers.Serializer):
    row = serializers.IntegerField()
    username = serializers.CharField()
    email = serializers.EmailField(allow_blank=True)
    full_name = serializers.CharField()
    member_code = serializers.CharField(allow_blank=True)
    role = serializers.CharField()
    temporary_password = serializers.CharField()


class MemberBulkImportRowErrorSerializer(serializers.Serializer):
    row = serializers.IntegerField()
    message = serializers.CharField()


class MemberBulkImportResultSerializer(serializers.Serializer):
    total_rows = serializers.IntegerField()
    valid_rows = serializers.IntegerField()
    created_users_count = serializers.IntegerField()
    linked_existing_count = serializers.IntegerField()
    enrolled_class_count = serializers.IntegerField()
    failed_count = serializers.IntegerField()
    dry_run = serializers.BooleanField()
    created_accounts = MemberBulkImportAccountSerializer(many=True)
    errors = MemberBulkImportRowErrorSerializer(many=True)
