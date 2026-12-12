from django.urls import path

from .certificate_views import PublicCertificateVerifyAPIView

urlpatterns = [
    path(
        'verify/<str:certificate_code>/',
        PublicCertificateVerifyAPIView.as_view(),
        name='public-certificate-verify',
    ),
]
