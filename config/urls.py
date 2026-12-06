from django.contrib import admin
from django.urls import include, path

from .auth_views import (
    CurrentUserProfileAPIView,
    ThrottledTokenObtainPairView,
    ThrottledTokenRefreshView,
)

urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/auth/token/', ThrottledTokenObtainPairView.as_view(), name='token-obtain-pair'),
    path('api/auth/token/refresh/', ThrottledTokenRefreshView.as_view(), name='token-refresh'),
    path('api/auth/me/', CurrentUserProfileAPIView.as_view(), name='auth-me'),
    path('api/exams/', include('exams.urls')),
    path('api/attempts/', include('attempts.urls')),
    path('api/', include('questions.urls')),
]
