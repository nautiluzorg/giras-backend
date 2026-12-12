from django.urls import path

from .invitation_views import (
    PublicInvitationDetailAPIView,
    PublicInvitationStartAPIView,
)

urlpatterns = [
    path(
        '<str:token>/',
        PublicInvitationDetailAPIView.as_view(),
        name='public-invitation-detail',
    ),
    path(
        '<str:token>/start/',
        PublicInvitationStartAPIView.as_view(),
        name='public-invitation-start',
    ),
]
