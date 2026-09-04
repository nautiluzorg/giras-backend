from django.urls import path

from .views import (
    StartAttemptAPIView,
    AttemptDetailAPIView,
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

]