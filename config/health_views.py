import time

from django.conf import settings
from django.core.cache import cache
from django.db import connection
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView


class HealthCheckSerializer(serializers.Serializer):
    status = serializers.CharField()
    database = serializers.CharField()


class ReadinessCheckSerializer(serializers.Serializer):
    status = serializers.CharField()
    database = serializers.CharField()
    db_latency_ms = serializers.FloatField()
    cache = serializers.CharField()
    timezone = serializers.CharField()
    version = serializers.CharField()


class HealthCheckAPIView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    @extend_schema(responses={200: HealthCheckSerializer, 503: HealthCheckSerializer})
    def get(self, request):
        try:
            with connection.cursor() as cursor:
                cursor.execute('SELECT 1')
                cursor.fetchone()
        except Exception:
            return Response(
                {'status': 'error', 'database': 'unavailable'},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        return Response(
            {'status': 'ok', 'database': 'ok'},
            status=status.HTTP_200_OK,
        )


class ReadinessCheckAPIView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    @extend_schema(responses={200: ReadinessCheckSerializer, 503: ReadinessCheckSerializer})
    def get(self, request):
        db_status = 'ok'
        db_latency_ms = 0.0
        start = time.perf_counter()
        try:
            with connection.cursor() as cursor:
                cursor.execute('SELECT 1')
                cursor.fetchone()
            db_latency_ms = round((time.perf_counter() - start) * 1000, 2)
        except Exception:
            db_status = 'unavailable'

        cache_status = 'ok'
        try:
            probe_key = 'giras_readiness_probe'
            cache.set(probe_key, '1', timeout=10)
            if cache.get(probe_key) != '1':
                cache_status = 'degraded'
        except Exception:
            cache_status = 'unavailable'

        overall_ok = db_status == 'ok' and cache_status == 'ok'
        payload = {
            'status': 'ok' if overall_ok else 'error',
            'database': db_status,
            'db_latency_ms': db_latency_ms,
            'cache': cache_status,
            'timezone': settings.TIME_ZONE,
            'version': getattr(settings, 'APP_VERSION', '1.0.0'),
        }
        return Response(
            payload,
            status=status.HTTP_200_OK if overall_ok else status.HTTP_503_SERVICE_UNAVAILABLE,
        )
