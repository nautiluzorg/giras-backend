from django.db import IntegrityError
from django.db.models import Q
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers, status
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from config.pagination import (
    PAGINATION_OPENAPI_PARAMETERS,
    paginate_response,
    paginated_serializer_class,
)
from config.permissions import is_admin_user
from organizations.models import Organization
from organizations.permissions import (
    ORG_ADMIN_ROLES,
    IsOrgStaff,
    IsOrgTeachingStaff,
    user_has_org_role,
)

from .import_service import bulk_import_questions
from .master_serializers import (
    QuestionBankMasterSerializer,
    QuestionStimulusMasterSerializer,
)
from .models import (
    ContentVisibility,
    Question,
    QuestionBank,
    QuestionStimulus,
    QuestionVersion,
)
from .serializers import (
    CreateNewQuestionVersionInputSerializer,
    QuestionManualCreateSerializer,
    QuestionReviewInputSerializer,
    QuestionReviewSerializer,
    QuestionVersionDetailSerializer,
    QuestionVersionListSerializer,
    QuestionVersionUpdateSerializer,
    WorkflowCommentInputSerializer,
)
from .services.authoring import (
    QuestionAuthoringError,
    create_manual_question,
    create_new_question_version,
    update_question_version,
)
from .services.review import (
    SCORE_FIELDS,
    QuestionReviewError,
    QuestionWorkflowStateError,
    publish_question_version,
    retire_question_version,
    review_question_version,
    submit_version_for_review,
)
from .services.tenant import (
    filter_accessible_question_banks,
    filter_accessible_question_versions,
    filter_accessible_stimuli,
)

PaginatedOrgQuestionBankSerializer = paginated_serializer_class(
    QuestionBankMasterSerializer,
    'PaginatedOrgQuestionBankList',
)
PaginatedOrgStimulusSerializer = paginated_serializer_class(
    QuestionStimulusMasterSerializer,
    'PaginatedOrgStimulusList',
)
PaginatedOrgQuestionVersionSerializer = paginated_serializer_class(
    QuestionVersionListSerializer,
    'PaginatedOrgQuestionVersionList',
)


def _get_org_or_404(request, org_id: int) -> Organization:
    qs = Organization.objects.all()
    if not is_admin_user(request.user):
        qs = qs.filter(is_active=True)
    return get_object_or_404(qs, pk=org_id)


def _parse_bool_param(request, name: str) -> bool:
    return (request.query_params.get(name) or '').strip().lower() in {'true', '1', 'yes'}


def _get_org_owned_version_or_404(org: Organization, version_id: int) -> QuestionVersion:
    return get_object_or_404(
        QuestionVersion.objects.select_related('question'),
        pk=version_id,
        question__organization=org,
    )


class OrgQuestionBankListCreateAPIView(APIView):
    def get_permissions(self):
        if self.request.method == 'POST':
            return [IsOrgTeachingStaff()]
        return [IsOrgStaff()]

    @extend_schema(
        operation_id='org_question_banks_list',
        parameters=[
            *PAGINATION_OPENAPI_PARAMETERS,
            OpenApiParameter(name='include_platform', type=bool, required=False),
            OpenApiParameter(name='is_active', type=bool, required=False),
            OpenApiParameter(name='search', type=str, required=False),
        ],
        responses={200: PaginatedOrgQuestionBankSerializer},
    )
    def get(self, request, org_id):
        org = _get_org_or_404(request, org_id)
        include_platform = _parse_bool_param(request, 'include_platform')
        qs = filter_accessible_question_banks(
            QuestionBank.objects.select_related('owner').prefetch_related('categories'),
            org,
            include_platform=include_platform,
        )

        is_active = (request.query_params.get('is_active') or '').strip().lower()
        if is_active in {'true', '1'}:
            qs = qs.filter(is_active=True)
        elif is_active in {'false', '0'}:
            qs = qs.filter(is_active=False)

        search = (request.query_params.get('search') or '').strip()
        if search:
            qs = qs.filter(Q(code__icontains=search) | Q(name__icontains=search))

        return paginate_response(
            request,
            qs.order_by('name', 'id'),
            QuestionBankMasterSerializer,
            view=self,
        )

    @extend_schema(
        operation_id='org_question_banks_create',
        request=QuestionBankMasterSerializer,
        responses={201: QuestionBankMasterSerializer},
    )
    def post(self, request, org_id):
        org = _get_org_or_404(request, org_id)
        serializer = QuestionBankMasterSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        requested_vis = serializer.validated_data.get('visibility', ContentVisibility.ORG_PRIVATE)
        if requested_vis == ContentVisibility.PLATFORM_PUBLIC:
            requested_vis = ContentVisibility.ORG_PRIVATE
        try:
            bank = serializer.save(
                organization=org,
                visibility=requested_vis,
                owner=request.user,
            )
        except IntegrityError:
            return Response(
                {'detail': 'Kode bank soal sudah digunakan.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(QuestionBankMasterSerializer(bank).data, status=status.HTTP_201_CREATED)


class OrgQuestionBankDetailAPIView(APIView):
    def get_permissions(self):
        if self.request.method == 'PATCH':
            return [IsOrgTeachingStaff()]
        return [IsOrgStaff()]

    @extend_schema(
        operation_id='org_question_banks_detail',
        responses={200: QuestionBankMasterSerializer},
    )
    def get(self, request, org_id, bank_id):
        org = _get_org_or_404(request, org_id)
        bank = get_object_or_404(
            filter_accessible_question_banks(
                QuestionBank.objects.select_related('owner').prefetch_related('categories'),
                org,
                include_platform=True,
            ),
            pk=bank_id,
        )
        return Response(QuestionBankMasterSerializer(bank).data, status=status.HTTP_200_OK)

    @extend_schema(
        operation_id='org_question_banks_update',
        request=QuestionBankMasterSerializer,
        responses={200: QuestionBankMasterSerializer},
    )
    def patch(self, request, org_id, bank_id):
        org = _get_org_or_404(request, org_id)
        bank = get_object_or_404(QuestionBank, pk=bank_id, organization=org)
        serializer = QuestionBankMasterSerializer(bank, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        requested_vis = serializer.validated_data.get('visibility', bank.visibility)
        if requested_vis == ContentVisibility.PLATFORM_PUBLIC:
            return Response(
                {'detail': 'Bank soal organisasi tidak dapat diubah menjadi PLATFORM_PUBLIC.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        updated = serializer.save()
        return Response(QuestionBankMasterSerializer(updated).data, status=status.HTTP_200_OK)


class OrgQuestionStimulusListCreateAPIView(APIView):
    def get_permissions(self):
        if self.request.method == 'POST':
            return [IsOrgTeachingStaff()]
        return [IsOrgStaff()]

    @extend_schema(
        operation_id='org_stimuli_list',
        parameters=[
            *PAGINATION_OPENAPI_PARAMETERS,
            OpenApiParameter(name='include_platform', type=bool, required=False),
            OpenApiParameter(name='search', type=str, required=False),
        ],
        responses={200: PaginatedOrgStimulusSerializer},
    )
    def get(self, request, org_id):
        org = _get_org_or_404(request, org_id)
        qs = filter_accessible_stimuli(
            QuestionStimulus.objects.select_related('source'),
            org,
            include_platform=_parse_bool_param(request, 'include_platform'),
        )
        search = (request.query_params.get('search') or '').strip()
        if search:
            qs = qs.filter(Q(title__icontains=search) | Q(content__icontains=search))
        return paginate_response(
            request,
            qs.order_by('-created_at', '-id'),
            QuestionStimulusMasterSerializer,
            view=self,
        )

    @extend_schema(
        operation_id='org_stimuli_create',
        request=QuestionStimulusMasterSerializer,
        responses={201: QuestionStimulusMasterSerializer},
    )
    def post(self, request, org_id):
        org = _get_org_or_404(request, org_id)
        serializer = QuestionStimulusMasterSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        requested_vis = serializer.validated_data.get('visibility', ContentVisibility.ORG_PRIVATE)
        if requested_vis == ContentVisibility.PLATFORM_PUBLIC:
            requested_vis = ContentVisibility.ORG_PRIVATE
        stimulus = serializer.save(
            organization=org,
            visibility=requested_vis,
            created_by=request.user,
        )
        return Response(
            QuestionStimulusMasterSerializer(stimulus).data,
            status=status.HTTP_201_CREATED,
        )


class OrgQuestionStimulusDetailAPIView(APIView):
    def get_permissions(self):
        if self.request.method == 'PATCH':
            return [IsOrgTeachingStaff()]
        return [IsOrgStaff()]

    @extend_schema(
        operation_id='org_stimuli_update',
        request=QuestionStimulusMasterSerializer,
        responses={200: QuestionStimulusMasterSerializer},
    )
    def patch(self, request, org_id, stimulus_id):
        org = _get_org_or_404(request, org_id)
        stimulus = get_object_or_404(QuestionStimulus, pk=stimulus_id, organization=org)
        serializer = QuestionStimulusMasterSerializer(stimulus, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        requested_vis = serializer.validated_data.get('visibility', stimulus.visibility)
        if requested_vis == ContentVisibility.PLATFORM_PUBLIC:
            return Response(
                {'detail': 'Stimulus organisasi tidak dapat diubah menjadi PLATFORM_PUBLIC.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        updated = serializer.save()
        return Response(QuestionStimulusMasterSerializer(updated).data, status=status.HTTP_200_OK)


class OrgQuestionListCreateAPIView(APIView):
    def get_permissions(self):
        if self.request.method == 'POST':
            return [IsOrgTeachingStaff()]
        return [IsOrgStaff()]

    @extend_schema(
        operation_id='org_questions_list',
        parameters=[
            *PAGINATION_OPENAPI_PARAMETERS,
            OpenApiParameter(name='include_platform', type=bool, required=False),
            OpenApiParameter(name='workflow_status', type=str, required=False),
            OpenApiParameter(name='question_type', type=str, required=False),
            OpenApiParameter(name='difficulty', type=str, required=False),
            OpenApiParameter(name='subject_id', type=int, required=False),
            OpenApiParameter(name='topic_id', type=int, required=False),
            OpenApiParameter(name='question_bank_id', type=int, required=False),
            OpenApiParameter(name='search', type=str, required=False),
        ],
        responses={200: PaginatedOrgQuestionVersionSerializer},
    )
    def get(self, request, org_id):
        org = _get_org_or_404(request, org_id)
        include_platform = _parse_bool_param(request, 'include_platform')
        qs = filter_accessible_question_versions(
            QuestionVersion.objects.select_related('question').prefetch_related('options'),
            org,
            include_platform=include_platform,
        ).order_by('-created_at', '-id')

        workflow_status = request.query_params.get('workflow_status')
        if workflow_status:
            normalized_status = workflow_status.strip().upper()
            resolved_status = QuestionVersion.STATUS_QUERY_ALIASES.get(
                normalized_status,
                normalized_status,
            )
            qs = qs.filter(workflow_status=resolved_status)

        question_type = request.query_params.get('question_type')
        if question_type:
            qs = qs.filter(question_type=question_type.strip().upper())

        difficulty = request.query_params.get('difficulty')
        if difficulty:
            qs = qs.filter(difficulty=difficulty.strip().upper())

        subject_id = (request.query_params.get('subject_id') or '').strip()
        if subject_id.isdigit():
            qs = qs.filter(subject_id=int(subject_id))

        topic_id = (request.query_params.get('topic_id') or '').strip()
        if topic_id.isdigit():
            qs = qs.filter(topic_id=int(topic_id))

        bank_id = (request.query_params.get('question_bank_id') or '').strip()
        if bank_id.isdigit():
            qs = qs.filter(question__bank_items__bank_id=int(bank_id)).distinct()

        search = (request.query_params.get('search') or '').strip()
        if search:
            qs = qs.filter(
                Q(question_text__icontains=search) | Q(question__code__icontains=search)
            )

        return paginate_response(request, qs, QuestionVersionListSerializer, view=self)

    @extend_schema(
        operation_id='org_questions_create',
        request=QuestionManualCreateSerializer,
        responses={201: QuestionVersionDetailSerializer},
    )
    def post(self, request, org_id):
        org = _get_org_or_404(request, org_id)
        input_serializer = QuestionManualCreateSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)

        try:
            version = create_manual_question(
                input_serializer.validated_data,
                author=request.user,
                organization=org,
                visibility=ContentVisibility.ORG_PRIVATE,
            )
        except QuestionAuthoringError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        version = QuestionVersion.objects.select_related('question').prefetch_related(
            'options', 'reviews', 'status_history',
        ).get(pk=version.pk)
        return Response(
            QuestionVersionDetailSerializer(version).data,
            status=status.HTTP_201_CREATED,
        )


class OrgQuestionVersionDetailAPIView(APIView):
    def get_permissions(self):
        if self.request.method in {'PATCH', 'PUT'}:
            return [IsOrgTeachingStaff()]
        return [IsOrgStaff()]

    @extend_schema(
        operation_id='org_question_versions_detail',
        responses={200: QuestionVersionDetailSerializer},
    )
    def get(self, request, org_id, version_id):
        org = _get_org_or_404(request, org_id)
        version = get_object_or_404(
            filter_accessible_question_versions(
                QuestionVersion.objects.select_related('question').prefetch_related(
                    'options', 'reviews', 'status_history',
                ),
                org,
                include_platform=True,
            ),
            pk=version_id,
        )
        return Response(QuestionVersionDetailSerializer(version).data, status=status.HTTP_200_OK)

    @extend_schema(
        operation_id='org_question_versions_update',
        request=QuestionVersionUpdateSerializer,
        responses={200: QuestionVersionDetailSerializer},
    )
    def patch(self, request, org_id, version_id):
        org = _get_org_or_404(request, org_id)
        version = _get_org_owned_version_or_404(org, version_id)
        input_serializer = QuestionVersionUpdateSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)

        stimulus_id = input_serializer.validated_data.get('stimulus_id')
        if stimulus_id is not None:
            allowed_stimulus = filter_accessible_stimuli(
                QuestionStimulus.objects.all(),
                org,
                include_platform=True,
            ).filter(pk=stimulus_id).exists()
            if not allowed_stimulus:
                return Response(
                    {'detail': 'stimulus_id tidak dapat diakses oleh organisasi ini.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        try:
            updated = update_question_version(
                version,
                input_serializer.validated_data,
                actor=request.user,
            )
        except QuestionWorkflowStateError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        except QuestionAuthoringError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        updated = QuestionVersion.objects.select_related('question').prefetch_related(
            'options', 'reviews', 'status_history',
        ).get(pk=updated.pk)
        return Response(QuestionVersionDetailSerializer(updated).data, status=status.HTTP_200_OK)


class OrgQuestionVersionBranchAPIView(APIView):
    permission_classes = [IsOrgTeachingStaff]

    @extend_schema(
        operation_id='org_question_versions_branch',
        request=CreateNewQuestionVersionInputSerializer,
        responses={201: QuestionVersionDetailSerializer},
    )
    def post(self, request, org_id, question_id):
        org = _get_org_or_404(request, org_id)
        question = get_object_or_404(Question, pk=question_id, organization=org)
        input_serializer = CreateNewQuestionVersionInputSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        validated = input_serializer.validated_data

        source_version = None
        if validated.get('source_version_id'):
            source_version = get_object_or_404(
                QuestionVersion,
                pk=validated['source_version_id'],
                question=question,
            )

        try:
            new_version = create_new_question_version(
                question,
                source_version=source_version,
                author=request.user,
                revision_reason=validated.get('revision_reason', ''),
            )
        except QuestionAuthoringError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        new_version = QuestionVersion.objects.select_related('question').prefetch_related(
            'options', 'reviews', 'status_history',
        ).get(pk=new_version.pk)
        return Response(
            QuestionVersionDetailSerializer(new_version).data,
            status=status.HTTP_201_CREATED,
        )


class OrgQuestionSubmitReviewAPIView(APIView):
    permission_classes = [IsOrgTeachingStaff]

    @extend_schema(
        operation_id='org_question_versions_submit_review',
        request=WorkflowCommentInputSerializer,
        responses={200: QuestionVersionDetailSerializer},
    )
    def post(self, request, org_id, version_id):
        org = _get_org_or_404(request, org_id)
        version = _get_org_owned_version_or_404(org, version_id)
        input_serializer = WorkflowCommentInputSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)

        try:
            updated = submit_version_for_review(
                version,
                actor=request.user,
                comment=input_serializer.validated_data.get('comment', ''),
            )
        except QuestionWorkflowStateError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)

        updated = QuestionVersion.objects.select_related('question').prefetch_related(
            'options', 'reviews', 'status_history',
        ).get(pk=updated.pk)
        return Response(QuestionVersionDetailSerializer(updated).data, status=status.HTTP_200_OK)


class OrgQuestionReviewAPIView(APIView):
    permission_classes = [IsOrgTeachingStaff]

    @extend_schema(
        operation_id='org_question_versions_review',
        request=QuestionReviewInputSerializer,
        responses={201: dict},
    )
    def post(self, request, org_id, version_id):
        org = _get_org_or_404(request, org_id)
        version = _get_org_owned_version_or_404(org, version_id)
        input_serializer = QuestionReviewInputSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        validated = input_serializer.validated_data

        scores = {field: validated[field] for field in SCORE_FIELDS if field in validated}
        try:
            review, updated = review_question_version(
                version,
                reviewer=request.user,
                decision=validated['decision'],
                comments=validated.get('comments', ''),
                scores=scores,
                reference_verified=validated.get('reference_verified', False),
            )
        except QuestionWorkflowStateError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        except QuestionReviewError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        updated = QuestionVersion.objects.select_related('question').prefetch_related(
            'options', 'reviews', 'status_history',
        ).get(pk=updated.pk)
        return Response(
            {
                'review': QuestionReviewSerializer(review).data,
                'version': QuestionVersionDetailSerializer(updated).data,
            },
            status=status.HTTP_201_CREATED,
        )


class OrgQuestionPublishAPIView(APIView):
    permission_classes = [IsOrgTeachingStaff]

    @extend_schema(
        operation_id='org_question_versions_publish',
        request=WorkflowCommentInputSerializer,
        responses={200: QuestionVersionDetailSerializer},
    )
    def post(self, request, org_id, version_id):
        org = _get_org_or_404(request, org_id)
        version = _get_org_owned_version_or_404(org, version_id)
        input_serializer = WorkflowCommentInputSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)

        try:
            updated = publish_question_version(
                version,
                actor=request.user,
                comment=input_serializer.validated_data.get('comment', ''),
            )
        except QuestionWorkflowStateError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)

        updated = QuestionVersion.objects.select_related('question').prefetch_related(
            'options', 'reviews', 'status_history',
        ).get(pk=updated.pk)
        return Response(QuestionVersionDetailSerializer(updated).data, status=status.HTTP_200_OK)


class OrgQuestionRetireAPIView(APIView):
    permission_classes = [IsOrgTeachingStaff]

    @extend_schema(
        operation_id='org_question_versions_retire',
        request=WorkflowCommentInputSerializer,
        responses={200: QuestionVersionDetailSerializer},
    )
    def post(self, request, org_id, version_id):
        org = _get_org_or_404(request, org_id)
        version = _get_org_owned_version_or_404(org, version_id)
        input_serializer = WorkflowCommentInputSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)

        try:
            updated = retire_question_version(
                version,
                actor=request.user,
                comment=input_serializer.validated_data.get('comment', ''),
            )
        except QuestionWorkflowStateError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)

        updated = QuestionVersion.objects.select_related('question').prefetch_related(
            'options', 'reviews', 'status_history',
        ).get(pk=updated.pk)
        return Response(QuestionVersionDetailSerializer(updated).data, status=status.HTTP_200_OK)


class OrgQuestionBulkImportInputSerializer(serializers.Serializer):
    file = serializers.FileField()
    question_bank_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    auto_publish = serializers.BooleanField(required=False, default=False)
    dry_run = serializers.BooleanField(required=False, default=False)


class OrgQuestionBulkImportAPIView(APIView):
    permission_classes = [IsOrgTeachingStaff]
    parser_classes = [MultiPartParser, FormParser]

    @extend_schema(
        operation_id='org_questions_bulk_import',
        request=OrgQuestionBulkImportInputSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request, org_id):
        org = _get_org_or_404(request, org_id)
        serializer = OrgQuestionBulkImportInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        bank = None
        if data.get('question_bank_id'):
            bank = QuestionBank.objects.filter(
                pk=data['question_bank_id'],
                organization=org,
            ).first()
            if bank is None:
                return Response(
                    {'detail': 'Bank soal tidak ditemukan pada organisasi ini.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        allow_auto_publish = user_has_org_role(request.user, org.id, ORG_ADMIN_ROLES)
        result = bulk_import_questions(
            uploaded_file=data['file'],
            user=request.user,
            auto_publish=data['auto_publish'],
            dry_run=data['dry_run'],
            organization=org,
            visibility=ContentVisibility.ORG_PRIVATE,
            question_bank=bank,
            allow_auto_publish=allow_auto_publish,
        )
        return Response(result, status=status.HTTP_200_OK)
