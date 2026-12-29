import os

from django.conf import settings
from django.db.models import Q
from django.http import HttpResponse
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
from config.permissions import (
    IsAuthorOrAdmin,
    IsInternalStaff,
    IsReviewerOrAdmin,
)
from config.tasks import dispatch_background_task, is_async_mode_enabled
from config.throttles import AIGenerationRateThrottle
from exams.models import Exam
from exams.services import get_active_revision

from .import_service import bulk_import_questions, generate_import_template_csv
from .media_service import upload_question_image_as_webp
from .models import (
    AIGenerationRun,
    AssessmentCategory,
    EducationLevel,
    ExamPromptProfile,
    ExamType,
    MarketCategory,
    Question,
    QuestionBank,
    QuestionVersion,
)
from .serializers import (
    AIGenerationRequestSerializer,
    AIGenerationRunSerializer,
    CreateNewQuestionVersionInputSerializer,
    QuestionManualCreateSerializer,
    QuestionReviewInputSerializer,
    QuestionReviewSerializer,
    QuestionVersionDetailSerializer,
    QuestionVersionListSerializer,
    QuestionVersionUpdateSerializer,
    SnapshotQuestionSerializer,
    WorkflowCommentInputSerializer,
)
from .services.authoring import (
    QuestionAuthoringError,
    create_manual_question,
    create_new_question_version,
    update_question_version,
)
from .services.providers import (
    AIProviderConfigurationError,
    AIProviderError,
    create_google_ai_generation_run,
    execute_google_ai_generation_run,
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


class ExamQuestionListAPIView(APIView):
    permission_classes = [IsInternalStaff]

    @extend_schema(responses=SnapshotQuestionSerializer(many=True))
    def get(self, request, exam_id):
        exam = get_object_or_404(
            Exam,
            id=exam_id,
            is_active=True,
        )

        revision = get_active_revision(exam)
        if revision is None:
            return Response(
                {'detail': 'Exam belum memiliki revision yang dipublish.'},
                status=status.HTTP_409_CONFLICT,
            )

        items = revision.items.prefetch_related('options').order_by('question_order')
        serializer = SnapshotQuestionSerializer(items, many=True)
        return Response(serializer.data)


class AIGenerationRunCreateAPIView(APIView):
    permission_classes = [IsAuthorOrAdmin]
    throttle_classes = [AIGenerationRateThrottle]

    @extend_schema(
        request=AIGenerationRequestSerializer,
        responses={201: AIGenerationRunSerializer, 202: AIGenerationRunSerializer},
    )
    def post(self, request):
        if isinstance(request.data, dict) and 'api_key' in request.data:
            return Response(
                {'detail': 'API key tidak boleh dikirim dari client.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        input_serializer = AIGenerationRequestSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        validated = dict(input_serializer.validated_data)

        prompt_template_version = validated.pop('prompt_template_version')
        auto_import = validated.pop('auto_import')
        async_override = validated.pop('async_mode', None)

        try:
            run, system_prompt = create_google_ai_generation_run(
                validated,
                created_by=request.user,
                prompt_template_version=prompt_template_version,
                require_api_key=True,
            )
        except AIProviderConfigurationError as exc:
            return Response(
                {'detail': str(exc)},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        if is_async_mode_enabled(async_override):
            dispatch_background_task(
                execute_google_ai_generation_run,
                run.pk,
                system_prompt=system_prompt,
                auto_import=auto_import,
                async_override=True,
            )
            run = AIGenerationRun.objects.prefetch_related('candidates').get(pk=run.pk)
            return Response(
                AIGenerationRunSerializer(run).data,
                status=status.HTTP_202_ACCEPTED,
            )

        try:
            execute_google_ai_generation_run(
                run.pk,
                system_prompt=system_prompt,
                auto_import=auto_import,
            )
        except AIProviderConfigurationError as exc:
            return Response(
                {'detail': str(exc)},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        except AIProviderError as exc:
            return Response(
                {'detail': str(exc)},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        run = AIGenerationRun.objects.prefetch_related('candidates').get(pk=run.pk)
        return Response(
            AIGenerationRunSerializer(run).data,
            status=status.HTTP_201_CREATED,
        )


class AIGenerationRunDetailAPIView(APIView):
    permission_classes = [IsInternalStaff]

    @extend_schema(responses=AIGenerationRunSerializer)
    def get(self, request, run_id):
        run = get_object_or_404(
            AIGenerationRun.objects.prefetch_related('candidates'),
            pk=run_id,
        )
        return Response(AIGenerationRunSerializer(run).data, status=status.HTTP_200_OK)


PaginatedQuestionVersionListSerializer = paginated_serializer_class(
    QuestionVersionListSerializer,
    'PaginatedQuestionVersionList',
)


class QuestionVersionListAPIView(APIView):
    permission_classes = [IsInternalStaff]

    @extend_schema(
        operation_id='question_versions_list',
        parameters=[
            *PAGINATION_OPENAPI_PARAMETERS,
            OpenApiParameter(name='workflow_status', type=str, required=False),
            OpenApiParameter(name='question_type', type=str, required=False),
            OpenApiParameter(name='difficulty', type=str, required=False),
            OpenApiParameter(name='category_id', type=int, required=False),
            OpenApiParameter(name='education_level_id', type=int, required=False),
            OpenApiParameter(name='subject_id', type=int, required=False),
            OpenApiParameter(name='topic_id', type=int, required=False),
            OpenApiParameter(name='is_ai_generated', type=bool, required=False),
            OpenApiParameter(name='search', type=str, required=False),
        ],
        responses=PaginatedQuestionVersionListSerializer,
    )
    def get(self, request):
        queryset = (
            QuestionVersion.objects.select_related('question')
            .prefetch_related('options')
            .order_by('-created_at', '-id')
        )

        workflow_status = request.query_params.get('workflow_status')
        if workflow_status:
            normalized_status = workflow_status.strip().upper()
            resolved_status = QuestionVersion.STATUS_QUERY_ALIASES.get(
                normalized_status,
                normalized_status,
            )
            queryset = queryset.filter(workflow_status=resolved_status)

        question_type = request.query_params.get('question_type')
        if question_type:
            queryset = queryset.filter(question_type=question_type)

        difficulty = request.query_params.get('difficulty')
        if difficulty:
            queryset = queryset.filter(difficulty=difficulty)

        category_id = request.query_params.get('category_id')
        if category_id and category_id.isdigit():
            queryset = queryset.filter(category_id=int(category_id))

        education_level_id = request.query_params.get('education_level_id')
        if education_level_id and education_level_id.isdigit():
            queryset = queryset.filter(education_level_id=int(education_level_id))

        subject_id = request.query_params.get('subject_id')
        if subject_id:
            queryset = queryset.filter(subject_id=subject_id)

        topic_id = request.query_params.get('topic_id')
        if topic_id:
            queryset = queryset.filter(topic_id=topic_id)

        is_ai_generated = request.query_params.get('is_ai_generated')
        if is_ai_generated is not None:
            lowered = is_ai_generated.strip().lower()
            if lowered in {'true', '1'}:
                queryset = queryset.filter(is_ai_generated=True)
            elif lowered in {'false', '0'}:
                queryset = queryset.filter(is_ai_generated=False)

        search = request.query_params.get('search', '').strip()
        if search:
            queryset = queryset.filter(
                Q(question_text__icontains=search) | Q(question__code__icontains=search)
            )

        return paginate_response(
            request,
            queryset,
            QuestionVersionListSerializer,
            view=self,
        )


class QuestionCreateAPIView(APIView):
    permission_classes = [IsAuthorOrAdmin]

    @extend_schema(
        request=QuestionManualCreateSerializer,
        responses={201: QuestionVersionDetailSerializer},
    )
    def post(self, request):
        input_serializer = QuestionManualCreateSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)

        try:
            version = create_manual_question(
                input_serializer.validated_data,
                author=request.user,
            )
        except QuestionAuthoringError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        version = QuestionVersion.objects.prefetch_related(
            'options', 'reviews', 'status_history',
        ).get(pk=version.pk)
        return Response(
            QuestionVersionDetailSerializer(version).data,
            status=status.HTTP_201_CREATED,
        )


class QuestionVersionBranchAPIView(APIView):
    permission_classes = [IsAuthorOrAdmin]

    @extend_schema(
        request=CreateNewQuestionVersionInputSerializer,
        responses={201: QuestionVersionDetailSerializer},
    )
    def post(self, request, question_id):
        question = get_object_or_404(Question, pk=question_id)
        input_serializer = CreateNewQuestionVersionInputSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        validated = input_serializer.validated_data

        source_version = None
        if validated.get('source_version_id'):
            source_version = get_object_or_404(
                QuestionVersion,
                pk=validated['source_version_id'],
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

        new_version = QuestionVersion.objects.prefetch_related(
            'options', 'reviews', 'status_history',
        ).get(pk=new_version.pk)
        return Response(
            QuestionVersionDetailSerializer(new_version).data,
            status=status.HTTP_201_CREATED,
        )


class QuestionVersionDetailAPIView(APIView):
    def get_permissions(self):
        if self.request.method in {'PATCH', 'PUT'}:
            return [IsAuthorOrAdmin()]
        return [IsInternalStaff()]

    @extend_schema(
        operation_id='question_versions_detail',
        responses=QuestionVersionDetailSerializer,
    )
    def get(self, request, version_id):
        version = get_object_or_404(
            QuestionVersion.objects.prefetch_related('options', 'reviews', 'status_history'),
            pk=version_id,
        )
        return Response(
            QuestionVersionDetailSerializer(version).data,
            status=status.HTTP_200_OK,
        )

    def _update(self, request, version_id):
        version = get_object_or_404(QuestionVersion, pk=version_id)
        input_serializer = QuestionVersionUpdateSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)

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

        updated = QuestionVersion.objects.prefetch_related(
            'options', 'reviews', 'status_history',
        ).get(pk=updated.pk)
        return Response(
            QuestionVersionDetailSerializer(updated).data,
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        request=QuestionVersionUpdateSerializer,
        responses=QuestionVersionDetailSerializer,
    )
    def patch(self, request, version_id):
        return self._update(request, version_id)

    @extend_schema(
        request=QuestionVersionUpdateSerializer,
        responses=QuestionVersionDetailSerializer,
    )
    def put(self, request, version_id):
        return self._update(request, version_id)


class SubmitQuestionVersionForReviewAPIView(APIView):
    permission_classes = [IsAuthorOrAdmin]

    @extend_schema(
        request=WorkflowCommentInputSerializer,
        responses=QuestionVersionDetailSerializer,
    )
    def post(self, request, version_id):
        version = get_object_or_404(QuestionVersion, pk=version_id)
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

        updated = QuestionVersion.objects.prefetch_related(
            'options', 'reviews', 'status_history',
        ).get(pk=updated.pk)
        return Response(QuestionVersionDetailSerializer(updated).data, status=status.HTTP_200_OK)


class ReviewQuestionVersionAPIView(APIView):
    permission_classes = [IsReviewerOrAdmin]

    @extend_schema(
        request=QuestionReviewInputSerializer,
        responses={201: dict},
    )
    def post(self, request, version_id):
        version = get_object_or_404(QuestionVersion, pk=version_id)
        input_serializer = QuestionReviewInputSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        validated = input_serializer.validated_data
        scores = {field: validated.get(field) for field in SCORE_FIELDS}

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

        updated = QuestionVersion.objects.prefetch_related(
            'options', 'reviews', 'status_history',
        ).get(pk=updated.pk)
        return Response(
            {
                'review': QuestionReviewSerializer(review).data,
                'version': QuestionVersionDetailSerializer(updated).data,
            },
            status=status.HTTP_201_CREATED,
        )


class PublishQuestionVersionAPIView(APIView):
    permission_classes = [IsReviewerOrAdmin]

    @extend_schema(
        request=WorkflowCommentInputSerializer,
        responses=QuestionVersionDetailSerializer,
    )
    def post(self, request, version_id):
        version = get_object_or_404(QuestionVersion, pk=version_id)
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

        updated = QuestionVersion.objects.prefetch_related(
            'options', 'reviews', 'status_history',
        ).get(pk=updated.pk)
        return Response(QuestionVersionDetailSerializer(updated).data, status=status.HTTP_200_OK)


class RetireQuestionVersionAPIView(APIView):
    permission_classes = [IsReviewerOrAdmin]

    @extend_schema(
        request=WorkflowCommentInputSerializer,
        responses=QuestionVersionDetailSerializer,
    )
    def post(self, request, version_id):
        version = get_object_or_404(QuestionVersion, pk=version_id)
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

        updated = QuestionVersion.objects.prefetch_related(
            'options', 'reviews', 'status_history',
        ).get(pk=updated.pk)
        return Response(QuestionVersionDetailSerializer(updated).data, status=status.HTTP_200_OK)


class QuestionBulkImportInputSerializer(serializers.Serializer):
    file = serializers.FileField()
    auto_publish = serializers.BooleanField(required=False, default=False)
    dry_run = serializers.BooleanField(required=False, default=False)


class QuestionBulkImportResponseSerializer(serializers.Serializer):
    total_rows = serializers.IntegerField()
    valid_rows = serializers.IntegerField()
    created_count = serializers.IntegerField()
    failed_count = serializers.IntegerField()
    workflow_status = serializers.CharField()
    dry_run = serializers.BooleanField()
    created_version_ids = serializers.ListField(child=serializers.IntegerField())
    errors = serializers.ListField(child=serializers.DictField())


class QuestionImportTemplateAPIView(APIView):
    permission_classes = [IsAuthorOrAdmin]

    @extend_schema(responses={200: OpenApiTypes.BINARY})
    def get(self, request):
        csv_content = generate_import_template_csv()
        response = HttpResponse(csv_content, content_type='text/csv; charset=utf-8')
        response['Content-Disposition'] = 'attachment; filename="giras_template_import_soal.csv"'
        return response


class QuestionBulkImportAPIView(APIView):
    permission_classes = [IsAuthorOrAdmin]
    parser_classes = [MultiPartParser, FormParser]

    @extend_schema(
        request=QuestionBulkImportInputSerializer,
        responses={200: QuestionBulkImportResponseSerializer, 201: QuestionBulkImportResponseSerializer},
    )
    def post(self, request):
        serializer = QuestionBulkImportInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        result = bulk_import_questions(
            uploaded_file=serializer.validated_data['file'],
            user=request.user,
            auto_publish=serializer.validated_data.get('auto_publish', False),
            dry_run=serializer.validated_data.get('dry_run', False),
        )
        http_status = status.HTTP_200_OK if result['dry_run'] else status.HTTP_201_CREATED
        return Response(QuestionBulkImportResponseSerializer(result).data, status=http_status)


class QuestionMediaUploadInputSerializer(serializers.Serializer):
    file = serializers.ImageField()


class QuestionMediaUploadResponseSerializer(serializers.Serializer):
    url = serializers.CharField()
    path = serializers.CharField()
    width = serializers.IntegerField()
    height = serializers.IntegerField()
    size_bytes = serializers.IntegerField()
    format = serializers.CharField()


class QuestionMediaUploadAPIView(APIView):
    permission_classes = [IsAuthorOrAdmin]
    parser_classes = [MultiPartParser, FormParser]

    @extend_schema(
        request=QuestionMediaUploadInputSerializer,
        responses={201: QuestionMediaUploadResponseSerializer},
    )
    def post(self, request):
        uploaded = request.FILES.get('file')
        result = upload_question_image_as_webp(uploaded_file=uploaded, request=request)
        return Response(
            QuestionMediaUploadResponseSerializer(result).data,
            status=status.HTTP_201_CREATED,
        )


class QuestionMetadataItemSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    code = serializers.CharField()
    name = serializers.CharField()


class QuestionMetadataPromptProfileSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    code = serializers.CharField()
    name = serializers.CharField()
    exam_category_code = serializers.CharField(allow_null=True)
    education_level_code = serializers.CharField(allow_null=True)
    default_option_count = serializers.IntegerField()
    default_weighted_scoring = serializers.BooleanField()
    default_use_katex = serializers.BooleanField()


class QuestionMetadataResponseSerializer(serializers.Serializer):
    categories = QuestionMetadataItemSerializer(many=True)
    market_categories = QuestionMetadataItemSerializer(many=True)
    education_levels = QuestionMetadataItemSerializer(many=True)
    exam_types = QuestionMetadataItemSerializer(many=True)
    prompt_profiles = QuestionMetadataPromptProfileSerializer(many=True)
    question_banks = QuestionMetadataItemSerializer(many=True)
    ai_configured = serializers.BooleanField()
    ai_model = serializers.CharField()


class QuestionMetadataAPIView(APIView):
    permission_classes = [IsInternalStaff]

    @extend_schema(responses={200: QuestionMetadataResponseSerializer})
    def get(self, request):
        categories = list(
            AssessmentCategory.objects.filter(is_active=True)
            .order_by('display_order', 'name')
            .values('id', 'code', 'name')
        )
        market_categories = list(
            MarketCategory.objects.filter(is_active=True)
            .order_by('display_order', 'name')
            .values('id', 'code', 'name')
        )
        education_levels = list(
            EducationLevel.objects.filter(is_active=True)
            .order_by('display_order', 'name')
            .values('id', 'code', 'name')
        )
        exam_types = list(
            ExamType.objects.filter(is_active=True)
            .order_by('display_order', 'name')
            .values('id', 'code', 'name')
        )
        prompt_profiles = [
            {
                'id': profile.id,
                'code': profile.code,
                'name': profile.name,
                'exam_category_code': (
                    profile.exam_category.code if profile.exam_category_id else None
                ),
                'education_level_code': (
                    profile.education_level.code if profile.education_level_id else None
                ),
                'default_option_count': profile.default_option_count,
                'default_weighted_scoring': profile.default_weighted_scoring,
                'default_use_katex': profile.default_use_katex,
            }
            for profile in (
                ExamPromptProfile.objects.filter(is_active=True)
                .select_related('exam_category', 'education_level')
                .order_by('display_order', 'name')
            )
        ]
        question_banks = list(
            QuestionBank.objects.filter(is_active=True)
            .order_by('name')
            .values('id', 'code', 'name')
        )
        api_key = getattr(settings, 'GEMINI_API_KEY', '') or os.getenv('GEMINI_API_KEY', '')
        ai_model = (
            getattr(settings, 'GEMINI_MODEL', '')
            or os.getenv('GEMINI_MODEL', 'gemini-3.5-flash-lite')
        )
        return Response(
            QuestionMetadataResponseSerializer({
                'categories': categories,
                'market_categories': market_categories,
                'education_levels': education_levels,
                'exam_types': exam_types,
                'prompt_profiles': prompt_profiles,
                'question_banks': question_banks,
                'ai_configured': bool(api_key),
                'ai_model': ai_model,
            }).data,
            status=status.HTTP_200_OK,
        )
