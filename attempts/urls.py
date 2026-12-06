from django.urls import path

from .views import (
    AttemptDetailAPIView,
    AttemptQuestionListAPIView,
    AttemptResultAPIView,
    CTTAnalysisRunDetailAPIView,
    CreateCTTAnalysisRunAPIView,
    GradeAttemptResponseAPIView,
    SaveAttemptResponseAPIView,
    StartAttemptAPIView,
    SubmitAttemptAPIView,
)


urlpatterns = [
    path(
        'exams/<int:exam_id>/start/',
        StartAttemptAPIView.as_view(),
        name='start-attempt',
    ),
    path(
        '<int:attempt_id>/',
        AttemptDetailAPIView.as_view(),
        name='attempt-detail',
    ),
    path(
        '<int:attempt_id>/questions/',
        AttemptQuestionListAPIView.as_view(),
        name='attempt-questions',
    ),
    path(
        '<int:attempt_id>/responses/',
        SaveAttemptResponseAPIView.as_view(),
        name='save-attempt-response',
    ),
    path(
        '<int:attempt_id>/responses/<int:response_id>/grade/',
        GradeAttemptResponseAPIView.as_view(),
        name='grade-attempt-response',
    ),
    path(
        '<int:attempt_id>/submit/',
        SubmitAttemptAPIView.as_view(),
        name='submit-attempt',
    ),
    path(
        '<int:attempt_id>/result/',
        AttemptResultAPIView.as_view(),
        name='attempt-result',
    ),
    path(
        'revisions/<int:revision_id>/analysis-runs/',
        CreateCTTAnalysisRunAPIView.as_view(),
        name='create-ctt-analysis-run',
    ),
    path(
        'analysis-runs/<int:run_id>/',
        CTTAnalysisRunDetailAPIView.as_view(),
        name='ctt-analysis-run-detail',
    ),
]
