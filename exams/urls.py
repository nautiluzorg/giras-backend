from django.urls import path

from .views import (
    ExamListAPIView,
    ExamDetailAPIView,
)


urlpatterns = [
    path('', ExamListAPIView.as_view(), name='exam-list'),
    path('<int:pk>/',ExamDetailAPIView.as_view(),name='exam-detail',
),
]