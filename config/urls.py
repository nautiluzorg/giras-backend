import re

from django.conf import settings
from django.contrib import admin
from django.http import Http404
from django.urls import include, path, re_path
from django.views.static import serve
from drf_spectacular.views import (
    SpectacularAPIView,
    SpectacularRedocView,
    SpectacularSwaggerView,
)

from accounts.views import AdminAuditLogListAPIView

from .auth_views import (
    ThrottledTokenObtainPairView,
    ThrottledTokenRefreshView,
)
from .health_views import HealthCheckAPIView, ReadinessCheckAPIView

urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/health/', HealthCheckAPIView.as_view(), name='health-check'),
    path('api/health/ready/', ReadinessCheckAPIView.as_view(), name='readiness-check'),
    path('api/schema/', SpectacularAPIView.as_view(), name='api-schema'),
    path('api/docs/', SpectacularSwaggerView.as_view(url_name='api-schema'), name='api-docs'),
    path('api/redoc/', SpectacularRedocView.as_view(url_name='api-schema'), name='api-redoc'),
    path('api/auth/token/', ThrottledTokenObtainPairView.as_view(), name='token-obtain-pair'),
    path('api/auth/token/refresh/', ThrottledTokenRefreshView.as_view(), name='token-refresh'),
    path('api/admin/audit-logs/', AdminAuditLogListAPIView.as_view(), name='admin-audit-log-list'),
    path('api/auth/', include('accounts.urls')),
    path('api/organizations/', include('organizations.urls')),
    path('api/invitations/', include('corporate.public_urls')),
    path('api/certificates/', include('training.public_urls')),
    path('api/profiling/', include('profiling.urls')),
    path('api/readiness/', include('readiness.urls')),
    path('api/billing/', include('billing.urls')),
    path('api/exams/', include('exams.urls')),
    path('api/attempts/', include('attempts.urls')),
    path('api/', include('questions.urls')),
]

def _serve_media(request, path: str):
    if not settings.SERVE_MEDIA:
        raise Http404('Media serving via Django is disabled; serve /media/ via Nginx or CDN.')
    return serve(request, path, document_root=settings.MEDIA_ROOT)


if '://' not in settings.MEDIA_URL:
    _media_prefix = re.escape(settings.MEDIA_URL.lstrip('/'))
    urlpatterns += [
        re_path(rf'^{_media_prefix}(?P<path>.*)$', _serve_media, name='serve-media'),
    ]
