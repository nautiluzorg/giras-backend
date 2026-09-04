from django.urls import path

from .views import ExamQuestionListAPIView


urlpatterns = [
    path(
        'exams/<int:exam_id>/questions/',
        ExamQuestionListAPIView.as_view(),
        name='exam-question-list',
    ),
]