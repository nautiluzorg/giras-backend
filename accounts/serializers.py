from django.contrib.auth import get_user_model
from rest_framework import serializers
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer

from config.permissions import get_user_roles

from .models import ParticipantProfile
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
    class Meta:
        model = ParticipantProfile
        fields = [
            'full_name',
            'phone_number',
            'target_assessment',
            'province',
            'city',
            'institution_name',
            'email_verified',
            'email_verified_at',
            'privacy_consent_accepted_at',
            'privacy_policy_version',
        ]
        read_only_fields = [
            'email_verified',
            'email_verified_at',
            'privacy_consent_accepted_at',
            'privacy_policy_version',
        ]


class UserProfileResponseSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    username = serializers.CharField()
    email = serializers.EmailField(allow_blank=True)
    is_superuser = serializers.BooleanField()
    roles = serializers.ListField(child=serializers.CharField())
    profile = ParticipantProfileSerializer()

    @classmethod
    def from_user(cls, user) -> dict:
        profile = get_or_create_profile(user)
        return {
            'id': user.id,
            'username': user.username,
            'email': user.email,
            'is_superuser': user.is_superuser,
            'roles': get_user_roles(user),
            'profile': ParticipantProfileSerializer(profile).data,
        }


class RegisterParticipantInputSerializer(serializers.Serializer):
    full_name = serializers.CharField(min_length=3, max_length=150)
    email = serializers.EmailField()
    username = serializers.CharField(min_length=3, max_length=150, required=False, allow_blank=True)
    password = serializers.CharField(min_length=8, write_only=True)
    phone_number = serializers.CharField(max_length=30, required=False, allow_blank=True, default='')
    target_assessment = serializers.ChoiceField(
        choices=ParticipantProfile.TargetAssessment.choices,
        required=False,
        default=ParticipantProfile.TargetAssessment.GENERAL,
    )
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
    target_assessment = serializers.ChoiceField(
        choices=ParticipantProfile.TargetAssessment.choices,
        required=False,
    )
    province = serializers.CharField(max_length=100, required=False, allow_blank=True)
    city = serializers.CharField(max_length=100, required=False, allow_blank=True)
    institution_name = serializers.CharField(max_length=200, required=False, allow_blank=True)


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
