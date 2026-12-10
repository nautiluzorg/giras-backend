from django.core.cache import cache
from django.db.models import Q
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from config.cache_utils import get_taxonomy_cache_key, invalidate_public_catalog_cache
from config.permissions import IsAdminRole

from .models import (
    AssessmentCategory,
    EducationLevel,
    ExamPromptProfile,
    ExamType,
    MarketCategory,
)
from .taxonomy_serializers import (
    EducationLevelSerializer,
    ExamCategorySerializer,
    ExamPromptProfileSerializer,
    ExamTypeSerializer,
    MarketCategorySerializer,
    PublicCatalogTaxonomyResponseSerializer,
)


class PublicCatalogTaxonomyAPIView(APIView):
    permission_classes = [AllowAny]

    @extend_schema(
        operation_id='public_catalog_taxonomy',
        parameters=[
            OpenApiParameter(name='market_category', type=str, required=False),
            OpenApiParameter(name='education_level', type=str, required=False),
        ],
        responses={200: PublicCatalogTaxonomyResponseSerializer},
    )
    def get(self, request):
        market_code = request.query_params.get('market_category', '').strip()
        level_code = request.query_params.get('education_level', '').strip()

        cache_key = get_taxonomy_cache_key(market_code, level_code)
        cached = cache.get(cache_key)
        if cached is not None:
            return Response(cached, status=status.HTTP_200_OK)

        market_qs = MarketCategory.objects.filter(is_active=True).order_by('display_order', 'name')
        level_qs = (
            EducationLevel.objects.filter(is_active=True)
            .select_related('market_category')
            .order_by('display_order', 'name')
        )
        category_qs = (
            AssessmentCategory.objects.filter(is_active=True)
            .select_related('market_category')
            .prefetch_related('education_levels')
            .order_by('display_order', 'name')
        )
        exam_type_qs = ExamType.objects.filter(is_active=True).order_by('display_order', 'name')

        if market_code:
            level_qs = level_qs.filter(
                Q(market_category__code__iexact=market_code) | Q(market_category__isnull=True)
            )
            category_qs = category_qs.filter(market_category__code__iexact=market_code)

        if level_code:
            category_qs = category_qs.filter(education_levels__code__iexact=level_code).distinct()

        payload = PublicCatalogTaxonomyResponseSerializer({
            'market_categories': market_qs,
            'education_levels': level_qs,
            'exam_categories': category_qs,
            'exam_types': exam_type_qs,
        }).data
        cache.set(cache_key, payload, timeout=120)
        return Response(payload, status=status.HTTP_200_OK)


class AdminMarketCategoryListCreateAPIView(APIView):
    permission_classes = [IsAdminRole]

    @extend_schema(responses={200: MarketCategorySerializer(many=True)})
    def get(self, request):
        qs = MarketCategory.objects.all().order_by('display_order', 'name')
        return Response(MarketCategorySerializer(qs, many=True).data)

    @extend_schema(request=MarketCategorySerializer, responses={201: MarketCategorySerializer})
    def post(self, request):
        serializer = MarketCategorySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        invalidate_public_catalog_cache()
        return Response(MarketCategorySerializer(instance).data, status=status.HTTP_201_CREATED)


class AdminMarketCategoryDetailAPIView(APIView):
    permission_classes = [IsAdminRole]

    @extend_schema(request=MarketCategorySerializer, responses={200: MarketCategorySerializer})
    def patch(self, request, pk):
        instance = get_object_or_404(MarketCategory, pk=pk)
        serializer = MarketCategorySerializer(instance, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        updated = serializer.save()
        invalidate_public_catalog_cache()
        return Response(MarketCategorySerializer(updated).data)


class AdminEducationLevelListCreateAPIView(APIView):
    permission_classes = [IsAdminRole]

    @extend_schema(responses={200: EducationLevelSerializer(many=True)})
    def get(self, request):
        qs = EducationLevel.objects.select_related('market_category').order_by('display_order', 'name')
        return Response(EducationLevelSerializer(qs, many=True).data)

    @extend_schema(request=EducationLevelSerializer, responses={201: EducationLevelSerializer})
    def post(self, request):
        serializer = EducationLevelSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        invalidate_public_catalog_cache()
        return Response(EducationLevelSerializer(instance).data, status=status.HTTP_201_CREATED)


class AdminEducationLevelDetailAPIView(APIView):
    permission_classes = [IsAdminRole]

    @extend_schema(request=EducationLevelSerializer, responses={200: EducationLevelSerializer})
    def patch(self, request, pk):
        instance = get_object_or_404(EducationLevel, pk=pk)
        serializer = EducationLevelSerializer(instance, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        updated = serializer.save()
        invalidate_public_catalog_cache()
        return Response(EducationLevelSerializer(updated).data)


class AdminExamCategoryListCreateAPIView(APIView):
    permission_classes = [IsAdminRole]

    @extend_schema(responses={200: ExamCategorySerializer(many=True)})
    def get(self, request):
        qs = (
            AssessmentCategory.objects.select_related('market_category')
            .prefetch_related('education_levels')
            .order_by('display_order', 'name')
        )
        return Response(ExamCategorySerializer(qs, many=True).data)

    @extend_schema(request=ExamCategorySerializer, responses={201: ExamCategorySerializer})
    def post(self, request):
        serializer = ExamCategorySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        invalidate_public_catalog_cache()
        instance = (
            AssessmentCategory.objects.select_related('market_category')
            .prefetch_related('education_levels')
            .get(pk=instance.pk)
        )
        return Response(ExamCategorySerializer(instance).data, status=status.HTTP_201_CREATED)


class AdminExamCategoryDetailAPIView(APIView):
    permission_classes = [IsAdminRole]

    @extend_schema(request=ExamCategorySerializer, responses={200: ExamCategorySerializer})
    def patch(self, request, pk):
        instance = get_object_or_404(AssessmentCategory, pk=pk)
        serializer = ExamCategorySerializer(instance, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        updated = serializer.save()
        invalidate_public_catalog_cache()
        updated = (
            AssessmentCategory.objects.select_related('market_category')
            .prefetch_related('education_levels')
            .get(pk=updated.pk)
        )
        return Response(ExamCategorySerializer(updated).data)


class AdminExamTypeListCreateAPIView(APIView):
    permission_classes = [IsAdminRole]

    @extend_schema(responses={200: ExamTypeSerializer(many=True)})
    def get(self, request):
        qs = ExamType.objects.all().order_by('display_order', 'name')
        return Response(ExamTypeSerializer(qs, many=True).data)

    @extend_schema(request=ExamTypeSerializer, responses={201: ExamTypeSerializer})
    def post(self, request):
        serializer = ExamTypeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        invalidate_public_catalog_cache()
        return Response(ExamTypeSerializer(instance).data, status=status.HTTP_201_CREATED)


class AdminExamTypeDetailAPIView(APIView):
    permission_classes = [IsAdminRole]

    @extend_schema(request=ExamTypeSerializer, responses={200: ExamTypeSerializer})
    def patch(self, request, pk):
        instance = get_object_or_404(ExamType, pk=pk)
        serializer = ExamTypeSerializer(instance, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        updated = serializer.save()
        invalidate_public_catalog_cache()
        return Response(ExamTypeSerializer(updated).data)


class AdminExamPromptProfileListCreateAPIView(APIView):
    permission_classes = [IsAdminRole]

    @extend_schema(responses={200: ExamPromptProfileSerializer(many=True)})
    def get(self, request):
        qs = (
            ExamPromptProfile.objects.select_related('exam_category', 'education_level')
            .order_by('display_order', 'name')
        )
        return Response(ExamPromptProfileSerializer(qs, many=True).data)

    @extend_schema(
        request=ExamPromptProfileSerializer,
        responses={201: ExamPromptProfileSerializer},
    )
    def post(self, request):
        serializer = ExamPromptProfileSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        instance = ExamPromptProfile.objects.select_related(
            'exam_category',
            'education_level',
        ).get(pk=instance.pk)
        return Response(
            ExamPromptProfileSerializer(instance).data,
            status=status.HTTP_201_CREATED,
        )


class AdminExamPromptProfileDetailAPIView(APIView):
    permission_classes = [IsAdminRole]

    @extend_schema(
        request=ExamPromptProfileSerializer,
        responses={200: ExamPromptProfileSerializer},
    )
    def patch(self, request, pk):
        instance = get_object_or_404(ExamPromptProfile, pk=pk)
        serializer = ExamPromptProfileSerializer(instance, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        updated = serializer.save()
        updated = ExamPromptProfile.objects.select_related(
            'exam_category',
            'education_level',
        ).get(pk=updated.pk)
        return Response(ExamPromptProfileSerializer(updated).data)
