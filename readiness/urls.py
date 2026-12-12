from django.urls import path

from .views import (
    AdminReadinessMetricCreateAPIView,
    AdminReadinessMetricDetailAPIView,
    AdminReadinessTrackDetailAPIView,
    AdminReadinessTrackListCreateAPIView,
    ParticipantReadinessEntryDetailAPIView,
    ParticipantReadinessEntryListCreateAPIView,
    ParticipantReadinessTrackListAPIView,
    ParticipantReadinessTrackSummaryAPIView,
)

urlpatterns = [
    path(
        'tracks/',
        ParticipantReadinessTrackListAPIView.as_view(),
        name='readiness-track-list',
    ),
    path(
        'tracks/<int:track_id>/summary/',
        ParticipantReadinessTrackSummaryAPIView.as_view(),
        name='readiness-track-summary',
    ),
    path(
        'entries/',
        ParticipantReadinessEntryListCreateAPIView.as_view(),
        name='readiness-entry-list-create',
    ),
    path(
        'entries/<int:entry_id>/',
        ParticipantReadinessEntryDetailAPIView.as_view(),
        name='readiness-entry-detail',
    ),
    path(
        'admin/tracks/',
        AdminReadinessTrackListCreateAPIView.as_view(),
        name='admin-readiness-track-list-create',
    ),
    path(
        'admin/tracks/<int:track_id>/',
        AdminReadinessTrackDetailAPIView.as_view(),
        name='admin-readiness-track-detail',
    ),
    path(
        'admin/tracks/<int:track_id>/metrics/',
        AdminReadinessMetricCreateAPIView.as_view(),
        name='admin-readiness-metric-create',
    ),
    path(
        'admin/tracks/<int:track_id>/metrics/<int:metric_id>/',
        AdminReadinessMetricDetailAPIView.as_view(),
        name='admin-readiness-metric-detail',
    ),
]
