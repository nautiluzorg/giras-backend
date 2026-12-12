"""REST API views & serializers for multi-media QuestionAsset management (global & organization)."""

from __future__ import annotations

from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers, status
from rest_framework.exceptions import ValidationError
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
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
from questions.asset_service import (
    delete_question_asset,
    update_question_asset,
    upload_question_asset,
)
from questions.models import QuestionAsset, QuestionStimulus, QuestionVersion


class QuestionAssetSerializer(serializers.ModelSerializer):
    asset_type_label = serializers.CharField(source='get_asset_type_display', read_only=True)
    uploaded_by_username = serializers.CharField(
        source='uploaded_by.username',
        read_only=True,
        default=None,
    )

    class Meta:
        model = QuestionAsset
        fields = [
            'id',
            'organization',
            'visibility',
            'stimulus',
            'question_version',
            'asset_type',
            'asset_type_label',
            'title',
            'file_url',
            'mime_type',
            'file_size_bytes',
            'duration_seconds',
            'max_plays',
            'display_order',
            'rights_owner',
            'license_type',
            'uploaded_by',
            'uploaded_by_username',
            'created_at',
        ]
        read_only_fields = fields


class QuestionAssetUploadInputSerializer(serializers.Serializer):
    file = serializers.FileField()
    asset_type = serializers.ChoiceField(
        choices=QuestionAsset.AssetType.choices,
        required=False,
        allow_null=True,
    )
    question_version_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    stimulus_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    title = serializers.CharField(max_length=200, required=False, allow_blank=True, default='')
    max_plays = serializers.IntegerField(min_value=0, max_value=100, required=False, default=0)
    duration_seconds = serializers.IntegerField(min_value=0, required=False, allow_null=True)
    display_order = serializers.IntegerField(min_value=1, required=False, default=1)
    rights_owner = serializers.CharField(max_length=200, required=False, allow_blank=True, default='')
    license_type = serializers.CharField(max_length=100, required=False, allow_blank=True, default='')


class QuestionAssetUpdateInputSerializer(serializers.Serializer):
    title = serializers.CharField(max_length=200, required=False, allow_blank=True)
    max_plays = serializers.IntegerField(min_value=0, max_value=100, required=False)
    duration_seconds = serializers.IntegerField(min_value=0, required=False, allow_null=True)
    display_order = serializers.IntegerField(min_value=1, required=False)
    rights_owner = serializers.CharField(max_length=200, required=False, allow_blank=True)
    license_type = serializers.CharField(max_length=100, required=False, allow_blank=True)


PaginatedQuestionAssetSerializer = paginated_serializer_class(
    QuestionAssetSerializer,
    'PaginatedQuestionAsset',
)


def _resolve_upload_targets(validated: dict) -> tuple[QuestionVersion | None, QuestionStimulus | None]:
    question_version = None
    stimulus = None
    qv_id = validated.get('question_version_id')
    if qv_id is not None:
        question_version = QuestionVersion.objects.select_related('question').filter(pk=qv_id).first()
        if question_version is None:
            raise ValidationError({'question_version_id': f'QuestionVersion #{qv_id} tidak ditemukan.'})

    stim_id = validated.get('stimulus_id')
    if stim_id is not None:
        stimulus = QuestionStimulus.objects.filter(pk=stim_id).first()
        if stimulus is None:
            raise ValidationError({'stimulus_id': f'QuestionStimulus #{stim_id} tidak ditemukan.'})

    return question_version, stimulus


def _filter_assets_queryset(qs, request):
    asset_type = request.query_params.get('asset_type', '').strip().upper()
    if asset_type:
        qs = qs.filter(asset_type=asset_type)
    qv_id = request.query_params.get('question_version_id', '').strip()
    if qv_id.isdigit():
        qs = qs.filter(question_version_id=int(qv_id))
    stim_id = request.query_params.get('stimulus_id', '').strip()
    if stim_id.isdigit():
        qs = qs.filter(stimulus_id=int(stim_id))
    search = request.query_params.get('search', '').strip()
    if search:
        qs = qs.filter(title__icontains=search)
    return qs


class QuestionAssetListCreateAPIView(APIView):
    permission_classes = [IsAuthorOrAdmin]
    parser_classes = [MultiPartParser, FormParser]

    @extend_schema(
        operation_id='questions_assets_list',
        parameters=[
            *PAGINATION_OPENAPI_PARAMETERS,
            OpenApiParameter(name='asset_type', type=str, required=False),
            OpenApiParameter(name='question_version_id', type=int, required=False),
            OpenApiParameter(name='stimulus_id', type=int, required=False),
            OpenApiParameter(name='search', type=str, required=False),
        ],
        responses=PaginatedQuestionAssetSerializer,
    )
    def get(self, request):
        qs = QuestionAsset.objects.select_related('uploaded_by').order_by('-created_at', '-id')
        qs = _filter_assets_queryset(qs, request)
        return paginate_response(request, qs, QuestionAssetSerializer, view=self)

    @extend_schema(
        request=QuestionAssetUploadInputSerializer,
        responses={201: QuestionAssetSerializer},
    )
    def post(self, request):
        serializer = QuestionAssetUploadInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        validated = serializer.validated_data
        question_version, stimulus = _resolve_upload_targets(validated)

        asset = upload_question_asset(
            uploaded_file=validated['file'],
            asset_type=validated.get('asset_type'),
            title=validated.get('title', ''),
            max_plays=validated.get('max_plays', 0),
            duration_seconds=validated.get('duration_seconds'),
            display_order=validated.get('display_order', 1),
            rights_owner=validated.get('rights_owner', ''),
            license_type=validated.get('license_type', ''),
            question_version=question_version,
            stimulus=stimulus,
            organization=None,
            uploaded_by=request.user,
            request=request,
        )
        return Response(QuestionAssetSerializer(asset).data, status=status.HTTP_201_CREATED)


class QuestionAssetDetailAPIView(APIView):
    permission_classes = [IsAuthorOrAdmin]
    parser_classes = [JSONParser, FormParser, MultiPartParser]

    def _get_asset(self, asset_id: int) -> QuestionAsset | None:
        return (
            QuestionAsset.objects
            .select_related('question_version', 'uploaded_by')
            .filter(pk=asset_id)
            .first()
        )

    @extend_schema(responses=QuestionAssetSerializer)
    def get(self, request, asset_id: int):
        asset = self._get_asset(asset_id)
        if asset is None:
            return Response({'detail': 'Aset tidak ditemukan.'}, status=status.HTTP_404_NOT_FOUND)
        return Response(QuestionAssetSerializer(asset).data, status=status.HTTP_200_OK)

    @extend_schema(
        request=QuestionAssetUpdateInputSerializer,
        responses=QuestionAssetSerializer,
    )
    def patch(self, request, asset_id: int):
        asset = self._get_asset(asset_id)
        if asset is None:
            return Response({'detail': 'Aset tidak ditemukan.'}, status=status.HTTP_404_NOT_FOUND)
        serializer = QuestionAssetUpdateInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        updated = update_question_asset(asset, serializer.validated_data)
        return Response(QuestionAssetSerializer(updated).data, status=status.HTTP_200_OK)

    @extend_schema(responses={204: None})
    def delete(self, request, asset_id: int):
        asset = self._get_asset(asset_id)
        if asset is None:
            return Response({'detail': 'Aset tidak ditemukan.'}, status=status.HTTP_404_NOT_FOUND)
        delete_question_asset(asset)
        return Response(status=status.HTTP_204_NO_CONTENT)


class OrgQuestionAssetListCreateAPIView(APIView):
    permission_classes = [IsOrgTeachingStaff]
    parser_classes = [MultiPartParser, FormParser]

    def _get_org(self, org_id: int) -> Organization | None:
        return Organization.objects.filter(pk=org_id, is_active=True).first()

    @extend_schema(
        operation_id='organizations_assets_list',
        parameters=[
            *PAGINATION_OPENAPI_PARAMETERS,
            OpenApiParameter(name='asset_type', type=str, required=False),
            OpenApiParameter(name='question_version_id', type=int, required=False),
            OpenApiParameter(name='stimulus_id', type=int, required=False),
            OpenApiParameter(name='search', type=str, required=False),
        ],
        responses=PaginatedQuestionAssetSerializer,
    )
    def get(self, request, org_id: int):
        org = self._get_org(org_id)
        if org is None:
            return Response({'detail': 'Organisasi tidak ditemukan.'}, status=status.HTTP_404_NOT_FOUND)
        qs = (
            QuestionAsset.objects
            .filter(organization=org)
            .select_related('uploaded_by')
            .order_by('-created_at', '-id')
        )
        qs = _filter_assets_queryset(qs, request)
        return paginate_response(request, qs, QuestionAssetSerializer, view=self)

    @extend_schema(
        request=QuestionAssetUploadInputSerializer,
        responses={201: QuestionAssetSerializer},
    )
    def post(self, request, org_id: int):
        org = self._get_org(org_id)
        if org is None:
            return Response({'detail': 'Organisasi tidak ditemukan.'}, status=status.HTTP_404_NOT_FOUND)
        serializer = QuestionAssetUploadInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        validated = serializer.validated_data
        question_version, stimulus = _resolve_upload_targets(validated)

        asset = upload_question_asset(
            uploaded_file=validated['file'],
            asset_type=validated.get('asset_type'),
            title=validated.get('title', ''),
            max_plays=validated.get('max_plays', 0),
            duration_seconds=validated.get('duration_seconds'),
            display_order=validated.get('display_order', 1),
            rights_owner=validated.get('rights_owner', ''),
            license_type=validated.get('license_type', ''),
            question_version=question_version,
            stimulus=stimulus,
            organization=org,
            uploaded_by=request.user,
            request=request,
        )
        return Response(QuestionAssetSerializer(asset).data, status=status.HTTP_201_CREATED)


class OrgQuestionAssetDetailAPIView(APIView):
    permission_classes = [IsOrgTeachingStaff]
    parser_classes = [JSONParser, FormParser, MultiPartParser]

    def _get_org_and_asset(self, org_id: int, asset_id: int):
        org = Organization.objects.filter(pk=org_id, is_active=True).first()
        if org is None:
            return None, None
        asset = (
            QuestionAsset.objects
            .select_related('question_version', 'uploaded_by')
            .filter(pk=asset_id, organization=org)
            .first()
        )
        return org, asset

    @extend_schema(responses=QuestionAssetSerializer)
    def get(self, request, org_id: int, asset_id: int):
        org, asset = self._get_org_and_asset(org_id, asset_id)
        if org is None or asset is None:
            return Response({'detail': 'Aset tidak ditemukan.'}, status=status.HTTP_404_NOT_FOUND)
        return Response(QuestionAssetSerializer(asset).data, status=status.HTTP_200_OK)

    @extend_schema(
        request=QuestionAssetUpdateInputSerializer,
        responses=QuestionAssetSerializer,
    )
    def patch(self, request, org_id: int, asset_id: int):
        org, asset = self._get_org_and_asset(org_id, asset_id)
        if org is None or asset is None:
            return Response({'detail': 'Aset tidak ditemukan.'}, status=status.HTTP_404_NOT_FOUND)
        serializer = QuestionAssetUpdateInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        updated = update_question_asset(asset, serializer.validated_data, organization=org)
        return Response(QuestionAssetSerializer(updated).data, status=status.HTTP_200_OK)

    @extend_schema(responses={204: None})
    def delete(self, request, org_id: int, asset_id: int):
        org, asset = self._get_org_and_asset(org_id, asset_id)
        if org is None or asset is None:
            return Response({'detail': 'Aset tidak ditemukan.'}, status=status.HTTP_404_NOT_FOUND)
        delete_question_asset(asset, organization=org)
        return Response(status=status.HTTP_204_NO_CONTENT)
