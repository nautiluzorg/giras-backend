from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.tokens import RefreshToken

from config.throttles import (
    LoginRateThrottle,
    PasswordResetRateThrottle,
    RegistrationRateThrottle,
)

from .serializers import (
    ChangePasswordInputSerializer,
    DeactivateAccountInputSerializer,
    LogoutInputSerializer,
    PasswordResetConfirmInputSerializer,
    PasswordResetRequestInputSerializer,
    RegisterParticipantInputSerializer,
    UpdateMyProfileInputSerializer,
    UserProfileResponseSerializer,
    VerifyEmailInputSerializer,
)
from .services import (
    AccountError,
    change_user_password,
    confirm_password_reset,
    deactivate_own_account,
    get_or_create_profile,
    register_participant,
    request_password_reset,
    send_verification_email,
    verify_email_token,
)


class RegisterParticipantAPIView(APIView):
    permission_classes = [AllowAny]
    throttle_classes = [RegistrationRateThrottle]

    @extend_schema(
        request=RegisterParticipantInputSerializer,
        responses={201: dict},
    )
    def post(self, request):
        serializer = RegisterParticipantInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            user, _profile = register_participant(**serializer.validated_data)
        except AccountError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        refresh = RefreshToken.for_user(user)
        return Response(
            {
                'access': str(refresh.access_token),
                'refresh': str(refresh),
                'user': UserProfileResponseSerializer.from_user(user),
                'detail': 'Registrasi berhasil. Tautan verifikasi telah dikirim ke email Anda.',
            },
            status=status.HTTP_201_CREATED,
        )


class MyProfileAPIView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(responses=UserProfileResponseSerializer)
    def get(self, request):
        return Response(UserProfileResponseSerializer.from_user(request.user))

    @extend_schema(
        request=UpdateMyProfileInputSerializer,
        responses=UserProfileResponseSerializer,
    )
    def patch(self, request):
        serializer = UpdateMyProfileInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        profile = get_or_create_profile(request.user)
        for field, value in serializer.validated_data.items():
            setattr(profile, field, value)
        profile.save()

        if 'full_name' in serializer.validated_data:
            parts = profile.full_name.strip().split(' ', 1)
            request.user.first_name = parts[0][:150] if parts and parts[0] else ''
            request.user.last_name = parts[1][:150] if len(parts) > 1 else ''
            request.user.save(update_fields=['first_name', 'last_name'])

        return Response(UserProfileResponseSerializer.from_user(request.user))


class VerifyEmailAPIView(APIView):
    permission_classes = [AllowAny]
    throttle_classes = [LoginRateThrottle]

    @extend_schema(request=VerifyEmailInputSerializer, responses=dict)
    def post(self, request):
        serializer = VerifyEmailInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            user, _profile = verify_email_token(**serializer.validated_data)
        except AccountError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            {
                'detail': 'Email berhasil diverifikasi.',
                'user': UserProfileResponseSerializer.from_user(user),
            },
            status=status.HTTP_200_OK,
        )


class ResendVerificationEmailAPIView(APIView):
    permission_classes = [IsAuthenticated]
    throttle_classes = [LoginRateThrottle]

    @extend_schema(request=None, responses=dict)
    def post(self, request):
        profile = get_or_create_profile(request.user)
        if profile.email_verified:
            return Response({'detail': 'Email akun Anda sudah terverifikasi.'})

        send_verification_email(request.user)
        return Response({'detail': 'Tautan verifikasi email telah dikirim ulang.'})


class PasswordResetRequestAPIView(APIView):
    permission_classes = [AllowAny]
    throttle_classes = [PasswordResetRateThrottle]

    @extend_schema(request=PasswordResetRequestInputSerializer, responses=dict)
    def post(self, request):
        serializer = PasswordResetRequestInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        request_password_reset(serializer.validated_data['email'])
        return Response(
            {
                'detail': (
                    'Jika email terdaftar, tautan untuk mengatur ulang password '
                    'telah dikirim ke kotak masuk Anda.'
                ),
            },
            status=status.HTTP_200_OK,
        )


class PasswordResetConfirmAPIView(APIView):
    permission_classes = [AllowAny]
    throttle_classes = [LoginRateThrottle]

    @extend_schema(request=PasswordResetConfirmInputSerializer, responses=dict)
    def post(self, request):
        serializer = PasswordResetConfirmInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            confirm_password_reset(**serializer.validated_data)
        except AccountError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            {'detail': 'Password berhasil diperbarui. Silakan masuk dengan password baru.'},
            status=status.HTTP_200_OK,
        )


class ChangePasswordAPIView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(request=ChangePasswordInputSerializer, responses=dict)
    def post(self, request):
        serializer = ChangePasswordInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            change_user_password(
                user=request.user,
                old_password=serializer.validated_data['old_password'],
                new_password=serializer.validated_data['new_password'],
            )
        except AccountError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response({'detail': 'Password berhasil diubah.'}, status=status.HTTP_200_OK)


class DeactivateAccountAPIView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(request=DeactivateAccountInputSerializer, responses=dict)
    def post(self, request):
        serializer = DeactivateAccountInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            deactivate_own_account(
                user=request.user,
                password=serializer.validated_data['password'],
            )
        except AccountError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            {'detail': 'Akun berhasil dinonaktifkan dan data pribadi telah dianonimkan.'},
            status=status.HTTP_200_OK,
        )


class LogoutAPIView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(request=LogoutInputSerializer, responses=dict)
    def post(self, request):
        serializer = LogoutInputSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        refresh_raw = serializer.validated_data.get('refresh', '').strip()
        if refresh_raw:
            try:
                token = RefreshToken(refresh_raw)
                token.blacklist()
            except TokenError:
                pass
        return Response({'detail': 'Sesi berhasil diakhiri.'}, status=status.HTTP_200_OK)
