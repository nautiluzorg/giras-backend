"""Global & Organization REST API views for Multi-Dimensional Profiling."""

from __future__ import annotations

from django.db.models import Q
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from config.pagination import (
    PAGINATION_OPENAPI_PARAMETERS,
    paginate_response,
    paginated_serializer_class,
)
from config.permissions import IsAuthorOrAdmin
from organizations.models import Organization
from organizations.permissions import IsOrgTeachingStaff

from .models import AssessmentDimension, DimensionInterpretationBand
from .serializers import AssessmentDimensionSerializer, DimensionInterpretationBandSerializer

PaginatedAssessmentDimensionSerializer = paginated_serializer_class(
    AssessmentDimensionSerializer,
    'PaginatedAssessmentDimension',
)


def _filter_dimensions(qs, request):
    fw = request.query_params.get('framework_code', '').strip().upper()
    if fw:
        qs = qs.filter(framework_code=fw)
    active = request.query_params.get('is_active', '').strip().lower()
    if active in ('true', '1'):
        qs = qs.filter(is_active=True)
    elif active in ('false', '0'):
        qs = qs.filter(is_active=False)
    search = request.query_params.get('search', '').strip()
    if search:
        qs = qs.filter(Q(code__icontains=search) | Q(name__icontains=search))
    return qs


class GlobalDimensionListCreateAPIView(APIView):
    permission_classes = [IsAuthorOrAdmin]

    @extend_schema(
        operation_id='profiling_dimensions_list',
        parameters=[
            *PAGINATION_OPENAPI_PARAMETERS,
            OpenApiParameter(name='framework_code', type=str, required=False),
            OpenApiParameter(name='is_active', type=bool, required=False),
            OpenApiParameter(name='search', type=str, required=False),
        ],
        responses=PaginatedAssessmentDimensionSerializer,
    )
    def get(self, request):
        qs = (
            AssessmentDimension.objects
            .filter(organization__isnull=True)
            .prefetch_related('interpretation_bands')
        )
        qs = _filter_dimensions(qs, request)
        return paginate_response(request, qs, AssessmentDimensionSerializer, view=self)

    @extend_schema(
        request=AssessmentDimensionSerializer,
        responses={201: AssessmentDimensionSerializer},
    )
    def post(self, request):
        serializer = AssessmentDimensionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        code = serializer.validated_data['code']
        if AssessmentDimension.objects.filter(organization__isnull=True, code=code).exists():
            return Response(
                {'code': [f'Dimensi global dengan kode "{code}" sudah ada.']},
                status=status.HTTP_400_BAD_REQUEST,
            )
        dim = serializer.save(organization=None, created_by=request.user)
        return Response(AssessmentDimensionSerializer(dim).data, status=status.HTTP_201_CREATED)


class GlobalDimensionDetailAPIView(APIView):
    permission_classes = [IsAuthorOrAdmin]

    def _get_obj(self, dimension_id: int) -> AssessmentDimension | None:
        return (
            AssessmentDimension.objects
            .filter(pk=dimension_id, organization__isnull=True)
            .prefetch_related('interpretation_bands')
            .first()
        )

    @extend_schema(responses=AssessmentDimensionSerializer)
    def get(self, request, dimension_id: int):
        dim = self._get_obj(dimension_id)
        if dim is None:
            return Response({'detail': 'Dimensi tidak ditemukan.'}, status=status.HTTP_404_NOT_FOUND)
        return Response(AssessmentDimensionSerializer(dim).data, status=status.HTTP_200_OK)

    @extend_schema(
        request=AssessmentDimensionSerializer,
        responses=AssessmentDimensionSerializer,
    )
    def patch(self, request, dimension_id: int):
        dim = self._get_obj(dimension_id)
        if dim is None:
            return Response({'detail': 'Dimensi tidak ditemukan.'}, status=status.HTTP_404_NOT_FOUND)
        serializer = AssessmentDimensionSerializer(dim, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        new_code = serializer.validated_data.get('code')
        if new_code and AssessmentDimension.objects.filter(
            organization__isnull=True, code=new_code
        ).exclude(pk=dim.pk).exists():
            return Response(
                {'code': [f'Dimensi global dengan kode "{new_code}" sudah ada.']},
                status=status.HTTP_400_BAD_REQUEST,
            )
        serializer.save()
        return Response(AssessmentDimensionSerializer(dim).data, status=status.HTTP_200_OK)

    @extend_schema(responses={204: None})
    def delete(self, request, dimension_id: int):
        dim = self._get_obj(dimension_id)
        if dim is None:
            return Response({'detail': 'Dimensi tidak ditemukan.'}, status=status.HTTP_404_NOT_FOUND)
        if dim.option_weights.exists():
            return Response(
                {'detail': 'Dimensi sedang digunakan oleh opsi soal dan tidak dapat dihapus.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        dim.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class GlobalDimensionBandListCreateAPIView(APIView):
    permission_classes = [IsAuthorOrAdmin]

    @extend_schema(
        operation_id='profiling_dimension_bands_list',
        responses=DimensionInterpretationBandSerializer(many=True),
    )
    def get(self, request, dimension_id: int):
        dim = AssessmentDimension.objects.filter(pk=dimension_id, organization__isnull=True).first()
        if dim is None:
            return Response({'detail': 'Dimensi tidak ditemukan.'}, status=status.HTTP_404_NOT_FOUND)
        bands = dim.interpretation_bands.all()
        return Response(DimensionInterpretationBandSerializer(bands, many=True).data)

    @extend_schema(
        request=DimensionInterpretationBandSerializer,
        responses={201: DimensionInterpretationBandSerializer},
    )
    def post(self, request, dimension_id: int):
        dim = AssessmentDimension.objects.filter(pk=dimension_id, organization__isnull=True).first()
        if dim is None:
            return Response({'detail': 'Dimensi tidak ditemukan.'}, status=status.HTTP_404_NOT_FOUND)
        serializer = DimensionInterpretationBandSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        band = serializer.save(dimension=dim)
        return Response(
            DimensionInterpretationBandSerializer(band).data,
            status=status.HTTP_201_CREATED,
        )


class GlobalDimensionBandDetailAPIView(APIView):
    permission_classes = [IsAuthorOrAdmin]

    @extend_schema(
        request=DimensionInterpretationBandSerializer,
        responses=DimensionInterpretationBandSerializer,
    )
    def patch(self, request, dimension_id: int, band_id: int):
        band = DimensionInterpretationBand.objects.filter(
            pk=band_id,
            dimension_id=dimension_id,
            dimension__organization__isnull=True,
        ).first()
        if band is None:
            return Response({'detail': 'Band interpretasi tidak ditemukan.'}, status=status.HTTP_404_NOT_FOUND)
        serializer = DimensionInterpretationBandSerializer(band, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(DimensionInterpretationBandSerializer(band).data)

    @extend_schema(responses={204: None})
    def delete(self, request, dimension_id: int, band_id: int):
        band = DimensionInterpretationBand.objects.filter(
            pk=band_id,
            dimension_id=dimension_id,
            dimension__organization__isnull=True,
        ).first()
        if band is None:
            return Response({'detail': 'Band interpretasi tidak ditemukan.'}, status=status.HTTP_404_NOT_FOUND)
        band.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class OrgDimensionListCreateAPIView(APIView):
    permission_classes = [IsOrgTeachingStaff]

    @extend_schema(
        operation_id='org_profiling_dimensions_list',
        parameters=[
            *PAGINATION_OPENAPI_PARAMETERS,
            OpenApiParameter(name='include_global', type=bool, required=False),
            OpenApiParameter(name='framework_code', type=str, required=False),
            OpenApiParameter(name='search', type=str, required=False),
        ],
        responses=PaginatedAssessmentDimensionSerializer,
    )
    def get(self, request, org_id: int):
        org = Organization.objects.filter(pk=org_id, is_active=True).first()
        if org is None:
            return Response({'detail': 'Organisasi tidak ditemukan.'}, status=status.HTTP_404_NOT_FOUND)
        include_global = request.query_params.get('include_global', '').strip().lower() in ('true', '1')
        if include_global:
            qs = AssessmentDimension.objects.filter(
                Q(organization=org) | Q(organization__isnull=True, is_active=True)
            )
        else:
            qs = AssessmentDimension.objects.filter(organization=org)
        qs = _filter_dimensions(qs.prefetch_related('interpretation_bands'), request)
        return paginate_response(request, qs, AssessmentDimensionSerializer, view=self)

    @extend_schema(
        request=AssessmentDimensionSerializer,
        responses={201: AssessmentDimensionSerializer},
    )
    def post(self, request, org_id: int):
        org = Organization.objects.filter(pk=org_id, is_active=True).first()
        if org is None:
            return Response({'detail': 'Organisasi tidak ditemukan.'}, status=status.HTTP_404_NOT_FOUND)
        serializer = AssessmentDimensionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        code = serializer.validated_data['code']
        if AssessmentDimension.objects.filter(organization=org, code=code).exists():
            return Response(
                {'code': [f'Dimensi organisasi dengan kode "{code}" sudah ada.']},
                status=status.HTTP_400_BAD_REQUEST,
            )
        dim = serializer.save(organization=org, created_by=request.user)
        return Response(AssessmentDimensionSerializer(dim).data, status=status.HTTP_201_CREATED)


class OrgDimensionDetailAPIView(APIView):
    permission_classes = [IsOrgTeachingStaff]

    def _get_dim(self, org_id: int, dimension_id: int) -> AssessmentDimension | None:
        return (
            AssessmentDimension.objects
            .filter(pk=dimension_id, organization_id=org_id, organization__is_active=True)
            .prefetch_related('interpretation_bands')
            .first()
        )

    @extend_schema(responses=AssessmentDimensionSerializer)
    def get(self, request, org_id: int, dimension_id: int):
        dim = self._get_dim(org_id, dimension_id)
        if dim is None:
            return Response({'detail': 'Dimensi tidak ditemukan.'}, status=status.HTTP_404_NOT_FOUND)
        return Response(AssessmentDimensionSerializer(dim).data)

    @extend_schema(
        request=AssessmentDimensionSerializer,
        responses=AssessmentDimensionSerializer,
    )
    def patch(self, request, org_id: int, dimension_id: int):
        dim = self._get_dim(org_id, dimension_id)
        if dim is None:
            return Response({'detail': 'Dimensi tidak ditemukan.'}, status=status.HTTP_404_NOT_FOUND)
        serializer = AssessmentDimensionSerializer(dim, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        new_code = serializer.validated_data.get('code')
        if new_code and AssessmentDimension.objects.filter(
            organization_id=org_id, code=new_code
        ).exclude(pk=dim.pk).exists():
            return Response(
                {'code': [f'Dimensi organisasi dengan kode "{new_code}" sudah ada.']},
                status=status.HTTP_400_BAD_REQUEST,
            )
        serializer.save()
        return Response(AssessmentDimensionSerializer(dim).data)

    @extend_schema(responses={204: None})
    def delete(self, request, org_id: int, dimension_id: int):
        dim = self._get_dim(org_id, dimension_id)
        if dim is None:
            return Response({'detail': 'Dimensi tidak ditemukan.'}, status=status.HTTP_404_NOT_FOUND)
        if dim.option_weights.exists():
            return Response(
                {'detail': 'Dimensi sedang digunakan oleh opsi soal dan tidak dapat dihapus.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        dim.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class OrgDimensionBandListCreateAPIView(APIView):
    permission_classes = [IsOrgTeachingStaff]

    @extend_schema(
        operation_id='org_profiling_dimension_bands_list',
        responses=DimensionInterpretationBandSerializer(many=True),
    )
    def get(self, request, org_id: int, dimension_id: int):
        dim = AssessmentDimension.objects.filter(
            pk=dimension_id,
            organization_id=org_id,
            organization__is_active=True,
        ).first()
        if dim is None:
            return Response({'detail': 'Dimensi tidak ditemukan.'}, status=status.HTTP_404_NOT_FOUND)
        return Response(
            DimensionInterpretationBandSerializer(dim.interpretation_bands.all(), many=True).data
        )

    @extend_schema(
        request=DimensionInterpretationBandSerializer,
        responses={201: DimensionInterpretationBandSerializer},
    )
    def post(self, request, org_id: int, dimension_id: int):
        dim = AssessmentDimension.objects.filter(
            pk=dimension_id,
            organization_id=org_id,
            organization__is_active=True,
        ).first()
        if dim is None:
            return Response({'detail': 'Dimensi tidak ditemukan.'}, status=status.HTTP_404_NOT_FOUND)
        serializer = DimensionInterpretationBandSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        band = serializer.save(dimension=dim)
        return Response(
            DimensionInterpretationBandSerializer(band).data,
            status=status.HTTP_201_CREATED,
        )


class OrgDimensionBandDetailAPIView(APIView):
    permission_classes = [IsOrgTeachingStaff]

    @extend_schema(
        request=DimensionInterpretationBandSerializer,
        responses=DimensionInterpretationBandSerializer,
    )
    def patch(self, request, org_id: int, dimension_id: int, band_id: int):
        band = DimensionInterpretationBand.objects.filter(
            pk=band_id,
            dimension_id=dimension_id,
            dimension__organization_id=org_id,
            dimension__organization__is_active=True,
        ).first()
        if band is None:
            return Response({'detail': 'Band interpretasi tidak ditemukan.'}, status=status.HTTP_404_NOT_FOUND)
        serializer = DimensionInterpretationBandSerializer(band, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(DimensionInterpretationBandSerializer(band).data)

    @extend_schema(responses={204: None})
    def delete(self, request, org_id: int, dimension_id: int, band_id: int):
        band = DimensionInterpretationBand.objects.filter(
            pk=band_id,
            dimension_id=dimension_id,
            dimension__organization_id=org_id,
            dimension__organization__is_active=True,
        ).first()
        if band is None:
            return Response({'detail': 'Band interpretasi tidak ditemukan.'}, status=status.HTTP_404_NOT_FOUND)
        band.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
