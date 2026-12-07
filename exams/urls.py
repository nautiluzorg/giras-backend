from django.urls import path

from .views import (
    ExamDetailAPIView,
    ExamLeaderboardAPIView,
    ExamListAPIView,
    ExamRevisionListCreateAPIView,
    PublishAssessmentRevisionAPIView,
)

urlpatterns = [
    path('', ExamListAPIView.as_view(), name='exam-list'),
    path('<int:pk>/', ExamDetailAPIView.as_view(), name='exam-detail'),
    path(
        '<int:exam_id>/leaderboard/',
        ExamLeaderboardAPIView.as_view(),
        name='exam-leaderboard',
    ),
    path(
        '<int:exam_id>/revisions/',
        ExamRevisionListCreateAPIView.as_view(),
        name='exam-revision-list-create',
    ),
    path(
        'revisions/<int:revision_id>/publish/',
        PublishAssessmentRevisionAPIView.as_view(),
        name='publish-assessment-revision',
    ),
]
