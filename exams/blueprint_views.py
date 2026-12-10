from django.db.models import Q
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from config.pagination import (
    PAGINATION_OPENAPI_PARAMETERS,
    paginate_response,
    paginated_serializer_class,
)
from config.permissions import IsAdminRole, IsInternalStaff

from .blueprint_serializers import (
    AssessmentBlueprintCreateSerializer,
    AssessmentBlueprintSerializer,
    BlueprintRuleSerializer,
)
from .models import AssessmentBlueprint, BlueprintRule

PaginatedAssessmentBlueprintSerializer = paginated_serializer_class(
    AssessmentBlueprintSerializer,
    'PaginatedAssessmentBlueprintList',
)


class AssessmentBlueprintListCreateAPIView(APIView):
    def get_permissions(self):
        if self.request.method == 'POST':
            return [IsAdminRole()]
        return [IsInternalStaff()]

    @extend_schema(
        operation_id='exams_blueprints_list',
        parameters=[
            *PAGINATION_OPENAPI_PARAMETERS,
            OpenApiParameter(name='category_id', type=int, required=False),
            OpenApiParameter(name='is_active', type=bool, required=False),
            OpenApiParameter(name='search', type=str, required=False),
        ],
        responses={200: PaginatedAssessmentBlueprintSerializer},
    )
    def get(self, request):
        qs = (
            AssessmentBlueprint.objects
            .select_related('category', 'created_by')
            .prefetch_related(
                'rules',
                'rules__subject',
                'rules__topic',
                'rules__competency',
                'rules__cognitive_level',
            )
            .order_by('name', 'id')
        )

        category_id = (request.query_params.get('category_id') or '').strip()
        if category_id.isdigit():
            qs = qs.filter(category_id=int(category_id))

        is_active = (request.query_params.get('is_active') or '').strip().lower()
        if is_active in {'true', '1'}:
            qs = qs.filter(is_active=True)
        elif is_active in {'false', '0'}:
            qs = qs.filter(is_active=False)

        search = (request.query_params.get('search') or '').strip()
        if search:
            qs = qs.filter(
                Q(code__icontains=search)
                | Q(name__icontains=search)
                | Q(version_label__icontains=search)
                | Q(regulation_reference__icontains=search)
            )

        return paginate_response(request, qs, AssessmentBlueprintSerializer, view=self)

    @extend_schema(
        operation_id='exams_blueprints_create',
        request=AssessmentBlueprintCreateSerializer,
        responses={201: AssessmentBlueprintSerializer},
    )
    def post(self, request):
        serializer = AssessmentBlueprintCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        blueprint = serializer.save(created_by=request.user)
        blueprint = (
            AssessmentBlueprint.objects
            .select_related('category', 'created_by')
            .prefetch_related(
                'rules',
                'rules__subject',
                'rules__topic',
                'rules__competency',
                'rules__cognitive_level',
            )
            .get(pk=blueprint.pk)
        )
        return Response(
            AssessmentBlueprintSerializer(blueprint).data,
            status=status.HTTP_201_CREATED,
        )


class AssessmentBlueprintDetailAPIView(APIView):
    def get_permissions(self):
        if self.request.method == 'PATCH':
            return [IsAdminRole()]
        return [IsInternalStaff()]

    def _get_blueprint(self, blueprint_id):
        return get_object_or_404(
            AssessmentBlueprint.objects
            .select_related('category', 'created_by')
            .prefetch_related(
                'rules',
                'rules__subject',
                'rules__topic',
                'rules__competency',
                'rules__cognitive_level',
            ),
            pk=blueprint_id,
        )

    @extend_schema(
        operation_id='exams_blueprints_detail',
        responses={200: AssessmentBlueprintSerializer},
    )
    def get(self, request, blueprint_id):
        blueprint = self._get_blueprint(blueprint_id)
        return Response(AssessmentBlueprintSerializer(blueprint).data, status=status.HTTP_200_OK)

    @extend_schema(
        operation_id='exams_blueprints_update',
        request=AssessmentBlueprintSerializer,
        responses={200: AssessmentBlueprintSerializer},
    )
    def patch(self, request, blueprint_id):
        blueprint = self._get_blueprint(blueprint_id)
        serializer = AssessmentBlueprintSerializer(blueprint, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        refreshed = self._get_blueprint(blueprint_id)
        return Response(AssessmentBlueprintSerializer(refreshed).data, status=status.HTTP_200_OK)


class BlueprintRuleCreateAPIView(APIView):
    permission_classes = [IsAdminRole]

    @extend_schema(
        operation_id='exams_blueprint_rules_create',
        request=BlueprintRuleSerializer,
        responses={201: BlueprintRuleSerializer},
    )
    def post(self, request, blueprint_id):
        blueprint = get_object_or_404(AssessmentBlueprint, pk=blueprint_id)
        serializer = BlueprintRuleSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        rule = serializer.save(blueprint=blueprint)
        return Response(BlueprintRuleSerializer(rule).data, status=status.HTTP_201_CREATED)


class BlueprintRuleDetailAPIView(APIView):
    permission_classes = [IsAdminRole]

    @extend_schema(
        operation_id='exams_blueprint_rules_update',
        request=BlueprintRuleSerializer,
        responses={200: BlueprintRuleSerializer},
    )
    def patch(self, request, blueprint_id, rule_id):
        rule = get_object_or_404(BlueprintRule, pk=rule_id, blueprint_id=blueprint_id)
        serializer = BlueprintRuleSerializer(rule, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        updated = serializer.save()
        return Response(BlueprintRuleSerializer(updated).data, status=status.HTTP_200_OK)

    @extend_schema(
        operation_id='exams_blueprint_rules_delete',
        responses={204: None},
    )
    def delete(self, request, blueprint_id, rule_id):
        rule = get_object_or_404(BlueprintRule, pk=rule_id, blueprint_id=blueprint_id)
        rule.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
