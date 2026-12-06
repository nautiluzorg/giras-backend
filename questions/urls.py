from django.urls import path

from .views import (
    AIGenerationRunCreateAPIView,
    AIGenerationRunDetailAPIView,
    ExamQuestionListAPIView,
    PublishQuestionVersionAPIView,
    QuestionVersionDetailAPIView,
    QuestionVersionListAPIView,
    RetireQuestionVersionAPIView,
    ReviewQuestionVersionAPIView,
    SubmitQuestionVersionForReviewAPIView,
)


urlpatterns = [
    path(
        'exams/<int:exam_id>/questions/',
        ExamQuestionListAPIView.as_view(),
        name='exam-question-list',
    ),
    path(
        'questions/ai-generation/',
        AIGenerationRunCreateAPIView.as_view(),
        name='ai-generation-create',
    ),
    path(
        'questions/ai-generation/<int:run_id>/',
        AIGenerationRunDetailAPIView.as_view(),
        name='ai-generation-detail',
    ),
    path(
        'questions/versions/',
        QuestionVersionListAPIView.as_view(),
        name='question-version-list',
    ),
    path(
        'questions/versions/<int:version_id>/',
        QuestionVersionDetailAPIView.as_view(),
        name='question-version-detail',
    ),
    path(
        'questions/versions/<int:version_id>/submit-review/',
        SubmitQuestionVersionForReviewAPIView.as_view(),
        name='question-version-submit-review',
    ),
    path(
        'questions/versions/<int:version_id>/reviews/',
        ReviewQuestionVersionAPIView.as_view(),
        name='question-version-review',
    ),
    path(
        'questions/versions/<int:version_id>/publish/',
        PublishQuestionVersionAPIView.as_view(),
        name='question-version-publish',
    ),
    path(
        'questions/versions/<int:version_id>/retire/',
        RetireQuestionVersionAPIView.as_view(),
        name='question-version-retire',
    ),
]
