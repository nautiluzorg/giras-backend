from django.urls import path

from .views import (
    ExamDetailAPIView,
    ExamListAPIView,
    PublishAssessmentRevisionAPIView,
)


urlpatterns = [
    path('', ExamListAPIView.as_view(), name='exam-list'),
    path('<int:pk>/', ExamDetailAPIView.as_view(), name='exam-detail'),
    path(
        'revisions/<int:revision_id>/publish/',
        PublishAssessmentRevisionAPIView.as_view(),
        name='publish-assessment-revision',
    ),
]
