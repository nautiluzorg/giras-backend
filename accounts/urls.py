from django.urls import path

from .views import (
    ChangePasswordAPIView,
    DeactivateAccountAPIView,
    ExportMyPersonalDataAPIView,
    LogoutAPIView,
    MyAvatarAPIView,
    MyProfileAPIView,
    PasswordResetConfirmAPIView,
    PasswordResetRequestAPIView,
    RegisterParticipantAPIView,
    ResendVerificationEmailAPIView,
    VerifyEmailAPIView,
)

urlpatterns = [
    path('register/', RegisterParticipantAPIView.as_view(), name='auth-register'),
    path('logout/', LogoutAPIView.as_view(), name='auth-logout'),
    path('me/', MyProfileAPIView.as_view(), name='auth-me'),
    path('me/avatar/', MyAvatarAPIView.as_view(), name='auth-me-avatar'),
    path('me/export-data/', ExportMyPersonalDataAPIView.as_view(), name='auth-me-export-data'),
    path('verify-email/', VerifyEmailAPIView.as_view(), name='auth-verify-email'),
    path('resend-verification/', ResendVerificationEmailAPIView.as_view(), name='auth-resend-verification'),
    path('password-reset/', PasswordResetRequestAPIView.as_view(), name='auth-password-reset'),
    path('password-reset/confirm/', PasswordResetConfirmAPIView.as_view(), name='auth-password-reset-confirm'),
    path('change-password/', ChangePasswordAPIView.as_view(), name='auth-change-password'),
    path('deactivate-account/', DeactivateAccountAPIView.as_view(), name='auth-deactivate-account'),
]
