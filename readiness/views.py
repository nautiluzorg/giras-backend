"""Participant & Admin REST API views for Non-CBT Readiness Trackers."""

from __future__ import annotations

from django.db.models import Prefetch
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from config.pagination import (
    PAGINATION_OPENAPI_PARAMETERS,
    paginate_response,
    paginated_serializer_class,
)
from config.permissions import IsAdminRole, IsParticipantOrAdmin

from .models import ParticipantReadinessEntry, ReadinessMetricDefinition, ReadinessTrack
from .serializers import (
    ParticipantReadinessEntrySerializer,
    ReadinessMetricDefinitionSerializer,
    ReadinessTrackSerializer,
)
from .services import build_participant_readiness_summary

PaginatedReadinessTrackSerializer = paginated_serializer_class(
    ReadinessTrackSerializer,
    'PaginatedReadinessTrack',
)
PaginatedParticipantReadinessEntrySerializer = paginated_serializer_class(
    ParticipantReadinessEntrySerializer,
    'PaginatedParticipantReadinessEntry',
)


class ParticipantReadinessTrackListAPIView(APIView):
    permission_classes = [IsParticipantOrAdmin]

    @extend_schema(
        operation_id='readiness_tracks_list',
        parameters=[
            *PAGINATION_OPENAPI_PARAMETERS,
            OpenApiParameter(name='category_type', type=str, required=False),
            OpenApiParameter(name='search', type=str, required=False),
        ],
        responses=PaginatedReadinessTrackSerializer,
    )
    def get(self, request):
        active_metrics = ReadinessMetricDefinition.objects.filter(is_active=True).order_by(
            'display_order', 'id'
        )
        qs = ReadinessTrack.objects.filter(is_active=True).prefetch_related(
            Prefetch('metrics', queryset=active_metrics)
        )
        cat = request.query_params.get('category_type', '').strip().upper()
        if cat:
            qs = qs.filter(category_type=cat)
        search = request.query_params.get('search', '').strip()
        if search:
            qs = qs.filter(title__icontains=search)
        return paginate_response(request, qs, ReadinessTrackSerializer, view=self)


class ParticipantReadinessTrackSummaryAPIView(APIView):
    permission_classes = [IsParticipantOrAdmin]

    @extend_schema(
        operation_id='readiness_track_summary',
        responses={200: OpenApiTypes.OBJECT},
    )
    def get(self, request, track_id: int):
        track = ReadinessTrack.objects.filter(pk=track_id, is_active=True).first()
        if track is None:
            return Response({'detail': 'Track kesiapan tidak ditemukan.'}, status=status.HTTP_404_NOT_FOUND)
        summary = build_participant_readiness_summary(request.user, track)
        return Response(summary, status=status.HTTP_200_OK)


class ParticipantReadinessEntryListCreateAPIView(APIView):
    permission_classes = [IsParticipantOrAdmin]

    @extend_schema(
        operation_id='readiness_entries_list',
        parameters=[
            *PAGINATION_OPENAPI_PARAMETERS,
            OpenApiParameter(name='track_id', type=int, required=False),
            OpenApiParameter(name='metric_id', type=int, required=False),
        ],
        responses=PaginatedParticipantReadinessEntrySerializer,
    )
    def get(self, request):
        qs = (
            ParticipantReadinessEntry.objects
            .filter(participant=request.user)
            .select_related('metric', 'metric__track')
            .order_by('-recorded_date', '-id')
        )
        track_id = request.query_params.get('track_id', '').strip()
        if track_id.isdigit():
            qs = qs.filter(metric__track_id=int(track_id))
        metric_id = request.query_params.get('metric_id', '').strip()
        if metric_id.isdigit():
            qs = qs.filter(metric_id=int(metric_id))
        return paginate_response(request, qs, ParticipantReadinessEntrySerializer, view=self)

    @extend_schema(
        request=ParticipantReadinessEntrySerializer,
        responses={201: ParticipantReadinessEntrySerializer},
    )
    def post(self, request):
        serializer = ParticipantReadinessEntrySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        entry = serializer.save(participant=request.user)
        return Response(
            ParticipantReadinessEntrySerializer(entry).data,
            status=status.HTTP_201_CREATED,
        )


class ParticipantReadinessEntryDetailAPIView(APIView):
    permission_classes = [IsParticipantOrAdmin]

    def _get_entry(self, user, entry_id: int) -> ParticipantReadinessEntry | None:
        return (
            ParticipantReadinessEntry.objects
            .select_related('metric', 'metric__track')
            .filter(pk=entry_id, participant=user)
            .first()
        )

    @extend_schema(
        request=ParticipantReadinessEntrySerializer,
        responses=ParticipantReadinessEntrySerializer,
    )
    def patch(self, request, entry_id: int):
        entry = self._get_entry(request.user, entry_id)
        if entry is None:
            return Response({'detail': 'Entri kesiapan tidak ditemukan.'}, status=status.HTTP_404_NOT_FOUND)
        serializer = ParticipantReadinessEntrySerializer(entry, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(ParticipantReadinessEntrySerializer(entry).data)

    @extend_schema(responses={204: None})
    def delete(self, request, entry_id: int):
        entry = self._get_entry(request.user, entry_id)
        if entry is None:
            return Response({'detail': 'Entri kesiapan tidak ditemukan.'}, status=status.HTTP_404_NOT_FOUND)
        entry.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class AdminReadinessTrackListCreateAPIView(APIView):
    permission_classes = [IsAdminRole]

    @extend_schema(
        operation_id='admin_readiness_tracks_list',
        parameters=[*PAGINATION_OPENAPI_PARAMETERS],
        responses=PaginatedReadinessTrackSerializer,
    )
    def get(self, request):
        qs = ReadinessTrack.objects.prefetch_related('metrics').order_by('display_order', 'title')
        return paginate_response(request, qs, ReadinessTrackSerializer, view=self)

    @extend_schema(
        request=ReadinessTrackSerializer,
        responses={201: ReadinessTrackSerializer},
    )
    def post(self, request):
        serializer = ReadinessTrackSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        track = serializer.save(created_by=request.user)
        return Response(ReadinessTrackSerializer(track).data, status=status.HTTP_201_CREATED)


class AdminReadinessTrackDetailAPIView(APIView):
    permission_classes = [IsAdminRole]

    @extend_schema(responses=ReadinessTrackSerializer)
    def get(self, request, track_id: int):
        track = ReadinessTrack.objects.prefetch_related('metrics').filter(pk=track_id).first()
        if track is None:
            return Response({'detail': 'Track tidak ditemukan.'}, status=status.HTTP_404_NOT_FOUND)
        return Response(ReadinessTrackSerializer(track).data)

    @extend_schema(
        request=ReadinessTrackSerializer,
        responses=ReadinessTrackSerializer,
    )
    def patch(self, request, track_id: int):
        track = ReadinessTrack.objects.filter(pk=track_id).first()
        if track is None:
            return Response({'detail': 'Track tidak ditemukan.'}, status=status.HTTP_404_NOT_FOUND)
        serializer = ReadinessTrackSerializer(track, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(ReadinessTrackSerializer(track).data)

    @extend_schema(responses={204: None})
    def delete(self, request, track_id: int):
        track = ReadinessTrack.objects.filter(pk=track_id).first()
        if track is None:
            return Response({'detail': 'Track tidak ditemukan.'}, status=status.HTTP_404_NOT_FOUND)
        track.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class AdminReadinessMetricCreateAPIView(APIView):
    permission_classes = [IsAdminRole]

    @extend_schema(
        request=ReadinessMetricDefinitionSerializer,
        responses={201: ReadinessMetricDefinitionSerializer},
    )
    def post(self, request, track_id: int):
        track = ReadinessTrack.objects.filter(pk=track_id).first()
        if track is None:
            return Response({'detail': 'Track tidak ditemukan.'}, status=status.HTTP_404_NOT_FOUND)
        serializer = ReadinessMetricDefinitionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        code = serializer.validated_data['code']
        if ReadinessMetricDefinition.objects.filter(track=track, code=code).exists():
            return Response(
                {'code': [f'Metrik dengan kode "{code}" sudah ada pada track ini.']},
                status=status.HTTP_400_BAD_REQUEST,
            )
        metric = serializer.save(track=track)
        return Response(
            ReadinessMetricDefinitionSerializer(metric).data,
            status=status.HTTP_201_CREATED,
        )


class AdminReadinessMetricDetailAPIView(APIView):
    permission_classes = [IsAdminRole]

    @extend_schema(
        request=ReadinessMetricDefinitionSerializer,
        responses=ReadinessMetricDefinitionSerializer,
    )
    def patch(self, request, track_id: int, metric_id: int):
        metric = ReadinessMetricDefinition.objects.filter(pk=metric_id, track_id=track_id).first()
        if metric is None:
            return Response({'detail': 'Metrik tidak ditemukan.'}, status=status.HTTP_404_NOT_FOUND)
        serializer = ReadinessMetricDefinitionSerializer(metric, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(ReadinessMetricDefinitionSerializer(metric).data)

    @extend_schema(responses={204: None})
    def delete(self, request, track_id: int, metric_id: int):
        metric = ReadinessMetricDefinition.objects.filter(pk=metric_id, track_id=track_id).first()
        if metric is None:
            return Response({'detail': 'Metrik tidak ditemukan.'}, status=status.HTTP_404_NOT_FOUND)
        metric.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
