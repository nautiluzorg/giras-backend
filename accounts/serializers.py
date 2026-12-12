from django.contrib.auth import get_user_model
from rest_framework import serializers
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer

from config.permissions import get_user_roles

from .models import AuditLog, ParticipantProfile
from .services import get_or_create_profile

User = get_user_model()


class FlexibleTokenObtainPairSerializer(TokenObtainPairSerializer):
    """Allow logging in using either username or email address."""

    def validate(self, attrs):
        identifier = (attrs.get(self.username_field) or '').strip()
        if identifier and '@' in identifier:
            matched_user = User.objects.filter(email__iexact=identifier).first()
            if matched_user is not None:
                attrs[self.username_field] = matched_user.get_username()
        return super().validate(attrs)


class ParticipantProfileSerializer(serializers.ModelSerializer):
    avatar_url = serializers.SerializerMethodField()
    education_level_code = serializers.CharField(
        source='education_level.code',
        read_only=True,
        default=None,
    )
    education_level_name = serializers.CharField(
        source='education_level.name',
        read_only=True,
        default=None,
    )
    target_exam_category_code = serializers.CharField(
        source='target_exam_category.code',
        read_only=True,
        default=None,
    )
    target_exam_category_name = serializers.CharField(
        source='target_exam_category.name',
        read_only=True,
        default=None,
    )

    class Meta:
        model = ParticipantProfile
        fields = [
            'full_name',
            'avatar_url',
            'phone_number',
            'target_assessment',
            'education_level',
            'education_level_code',
            'education_level_name',
            'target_exam_category',
            'target_exam_category_code',
            'target_exam_category_name',
            'province',
            'city',
            'institution_name',
            'email_verified',
            'email_verified_at',
            'must_change_password',
            'allow_public_ranking',
            'privacy_consent_accepted_at',
            'privacy_policy_version',
        ]
        read_only_fields = [
            'avatar_url',
            'education_level',
            'target_exam_category',
            'email_verified',
            'email_verified_at',
            'must_change_password',
            'privacy_consent_accepted_at',
            'privacy_policy_version',
        ]

    def get_avatar_url(self, obj: ParticipantProfile) -> str:
        url = (obj.avatar_url or '').strip()
        if not url:
            return ''
        request = self.context.get('request')
        if request is not None and url.startswith('/'):
            return request.build_absolute_uri(url)
        return url


class AvatarUploadInputSerializer(serializers.Serializer):
    file = serializers.FileField()


class UserProfileResponseSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    username = serializers.CharField()
    email = serializers.EmailField(allow_blank=True)
    is_superuser = serializers.BooleanField()
    roles = serializers.ListField(child=serializers.CharField())
    profile = ParticipantProfileSerializer()

    @classmethod
    def from_user(cls, user, *, request=None) -> dict:
        profile = get_or_create_profile(user)
        return {
            'id': user.id,
            'username': user.username,
            'email': user.email,
            'is_superuser': user.is_superuser,
            'roles': get_user_roles(user),
            'profile': ParticipantProfileSerializer(
                profile,
                context={'request': request},
            ).data,
        }


class RegisterParticipantInputSerializer(serializers.Serializer):
    full_name = serializers.CharField(min_length=3, max_length=150)
    email = serializers.EmailField()
    username = serializers.CharField(min_length=3, max_length=150, required=False, allow_blank=True)
    password = serializers.CharField(min_length=8, write_only=True)
    phone_number = serializers.CharField(max_length=30, required=False, allow_blank=True, default='')
    target_assessment = serializers.CharField(
        max_length=50,
        required=False,
        allow_blank=True,
        default=ParticipantProfile.TargetAssessment.GENERAL,
    )
    education_level_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    target_exam_category_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    province = serializers.CharField(max_length=100, required=False, allow_blank=True, default='')
    city = serializers.CharField(max_length=100, required=False, allow_blank=True, default='')
    institution_name = serializers.CharField(
        max_length=200,
        required=False,
        allow_blank=True,
        default='',
    )
    privacy_consent = serializers.BooleanField()


class UpdateMyProfileInputSerializer(serializers.Serializer):
    full_name = serializers.CharField(max_length=150, required=False, allow_blank=True)
    phone_number = serializers.CharField(max_length=30, required=False, allow_blank=True)
    target_assessment = serializers.CharField(max_length=50, required=False, allow_blank=True)
    education_level_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    target_exam_category_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    province = serializers.CharField(max_length=100, required=False, allow_blank=True)
    city = serializers.CharField(max_length=100, required=False, allow_blank=True)
    institution_name = serializers.CharField(max_length=200, required=False, allow_blank=True)
    allow_public_ranking = serializers.BooleanField(required=False)


class VerifyEmailInputSerializer(serializers.Serializer):
    uid = serializers.CharField()
    token = serializers.CharField()


class PasswordResetRequestInputSerializer(serializers.Serializer):
    email = serializers.EmailField()


class PasswordResetConfirmInputSerializer(serializers.Serializer):
    uid = serializers.CharField()
    token = serializers.CharField()
    new_password = serializers.CharField(min_length=8, write_only=True)


class ChangePasswordInputSerializer(serializers.Serializer):
    old_password = serializers.CharField(write_only=True)
    new_password = serializers.CharField(min_length=8, write_only=True)


class DeactivateAccountInputSerializer(serializers.Serializer):
    password = serializers.CharField(write_only=True)


class LogoutInputSerializer(serializers.Serializer):
    refresh = serializers.CharField(write_only=True, required=False, allow_blank=True, default='')


class AuditLogSerializer(serializers.ModelSerializer):
    actor_id = serializers.IntegerField(read_only=True)
    actor_username = serializers.CharField(source='actor.username', read_only=True, default=None)
    action_label = serializers.CharField(source='get_action_display', read_only=True)

    class Meta:
        model = AuditLog
        fields = [
            'id',
            'actor_id',
            'actor_username',
            'action',
            'action_label',
            'target_type',
            'target_id',
            'summary',
            'before_data',
            'after_data',
            'ip_address',
            'request_id',
            'created_at',
        ]
        read_only_fields = fields
