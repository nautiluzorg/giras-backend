from django.db.models import Q
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.tokens import RefreshToken

from config.pagination import (
    PAGINATION_OPENAPI_PARAMETERS,
    paginate_response,
    paginated_serializer_class,
)
from config.permissions import IsAdminRole
from config.throttles import (
    LoginRateThrottle,
    PasswordResetRateThrottle,
    RegistrationRateThrottle,
)

from .avatar_service import remove_participant_avatar, upload_participant_avatar
from .models import AuditLog
from .portability_service import build_personal_data_export
from .serializers import (
    AuditLogSerializer,
    AvatarUploadInputSerializer,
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
    update_participant_profile,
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
        return Response(UserProfileResponseSerializer.from_user(request.user, request=request))

    @extend_schema(
        request=UpdateMyProfileInputSerializer,
        responses=UserProfileResponseSerializer,
    )
    def patch(self, request):
        serializer = UpdateMyProfileInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            update_participant_profile(request.user, serializer.validated_data)
        except AccountError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(UserProfileResponseSerializer.from_user(request.user, request=request))


class MyAvatarAPIView(APIView):
    """Upload or remove the authenticated participant's profile photo (auto 400x400 WebP)."""

    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    @extend_schema(
        operation_id='auth_me_avatar_upload',
        request=AvatarUploadInputSerializer,
        responses=UserProfileResponseSerializer,
    )
    def post(self, request):
        uploaded_file = request.FILES.get('file') or request.FILES.get('avatar')
        upload_participant_avatar(
            user=request.user,
            uploaded_file=uploaded_file,
            request=request,
        )
        return Response(
            UserProfileResponseSerializer.from_user(request.user, request=request),
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        operation_id='auth_me_avatar_delete',
        responses=UserProfileResponseSerializer,
    )
    def delete(self, request):
        remove_participant_avatar(user=request.user)
        return Response(
            UserProfileResponseSerializer.from_user(request.user, request=request),
            status=status.HTTP_200_OK,
        )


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


PaginatedAuditLogSerializer = paginated_serializer_class(
    AuditLogSerializer,
    'PaginatedAuditLogList',
)


class AdminAuditLogListAPIView(APIView):
    permission_classes = [IsAdminRole]

    @extend_schema(
        operation_id='admin_audit_logs_list',
        parameters=[
            *PAGINATION_OPENAPI_PARAMETERS,
            OpenApiParameter(name='action', type=str, required=False),
            OpenApiParameter(name='target_type', type=str, required=False),
            OpenApiParameter(name='target_id', type=str, required=False),
            OpenApiParameter(name='actor_id', type=int, required=False),
            OpenApiParameter(name='search', type=str, required=False),
        ],
        responses={200: PaginatedAuditLogSerializer},
    )
    def get(self, request):
        qs = AuditLog.objects.select_related('actor').order_by('-created_at', '-id')

        action = (request.query_params.get('action') or '').strip()
        if action:
            qs = qs.filter(action__iexact=action)

        target_type = (request.query_params.get('target_type') or '').strip()
        if target_type:
            qs = qs.filter(target_type__iexact=target_type)

        target_id = (request.query_params.get('target_id') or '').strip()
        if target_id:
            qs = qs.filter(target_id=target_id)

        actor_id = (request.query_params.get('actor_id') or '').strip()
        if actor_id.isdigit():
            qs = qs.filter(actor_id=int(actor_id))

        search = (request.query_params.get('search') or '').strip()
        if search:
            qs = qs.filter(
                Q(summary__icontains=search)
                | Q(target_type__icontains=search)
                | Q(target_id__icontains=search)
                | Q(request_id__icontains=search)
                | Q(actor__username__icontains=search)
            )

        return paginate_response(request, qs, AuditLogSerializer, view=self)


class ExportMyPersonalDataAPIView(APIView):
    """UU No. 27 Tahun 2022 (UU PDP) self-service personal data portability endpoint."""

    permission_classes = [IsAuthenticated]
    throttle_classes = [PasswordResetRateThrottle]

    @extend_schema(
        operation_id='auth_me_export_data',
        responses={200: OpenApiTypes.OBJECT},
    )
    def get(self, request):
        ip = request.META.get('REMOTE_ADDR')
        payload = build_personal_data_export(request.user, ip_address=ip)
        return Response(payload, status=status.HTTP_200_OK)
