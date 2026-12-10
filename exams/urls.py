from django.urls import path

from .blueprint_views import (
    AssessmentBlueprintDetailAPIView,
    AssessmentBlueprintListCreateAPIView,
    BlueprintRuleCreateAPIView,
    BlueprintRuleDetailAPIView,
)
from .views import (
    ExamDetailAPIView,
    ExamLeaderboardAPIView,
    ExamListAPIView,
    ExamRevisionListCreateAPIView,
    ExamSessionDetailAPIView,
    ExamSessionListCreateAPIView,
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
    path(
        '<int:exam_id>/sessions/',
        ExamSessionListCreateAPIView.as_view(),
        name='exam-session-list-create',
    ),
    path(
        'sessions/<int:session_id>/',
        ExamSessionDetailAPIView.as_view(),
        name='exam-session-detail',
    ),
    path(
        'blueprints/',
        AssessmentBlueprintListCreateAPIView.as_view(),
        name='exam-blueprint-list-create',
    ),
    path(
        'blueprints/<int:blueprint_id>/',
        AssessmentBlueprintDetailAPIView.as_view(),
        name='exam-blueprint-detail',
    ),
    path(
        'blueprints/<int:blueprint_id>/rules/',
        BlueprintRuleCreateAPIView.as_view(),
        name='exam-blueprint-rule-create',
    ),
    path(
        'blueprints/<int:blueprint_id>/rules/<int:rule_id>/',
        BlueprintRuleDetailAPIView.as_view(),
        name='exam-blueprint-rule-detail',
    ),
]
