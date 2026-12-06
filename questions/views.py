from django.contrib.auth import get_user_model
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from exams.models import Exam
from exams.services import get_active_revision

from .models import AIGenerationRun, QuestionVersion
from .serializers import (
    AIGenerationRequestSerializer,
    AIGenerationRunSerializer,
    QuestionReviewInputSerializer,
    QuestionReviewSerializer,
    QuestionVersionDetailSerializer,
    QuestionVersionListSerializer,
    SnapshotQuestionSerializer,
    WorkflowCommentInputSerializer,
)
from .services.providers import (
    AIProviderConfigurationError,
    AIProviderError,
    run_google_ai_generation,
)
from .services.review import (
    QuestionReviewError,
    QuestionWorkflowStateError,
    SCORE_FIELDS,
    publish_question_version,
    retire_question_version,
    review_question_version,
    submit_version_for_review,
)


User = get_user_model()


def _resolve_actor(request):
    if getattr(request, 'user', None) and request.user.is_authenticated:
        return request.user
    return None


class ExamQuestionListAPIView(APIView):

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

        try:
            run = run_google_ai_generation(
                validated,
                created_by=_resolve_actor(request),
                prompt_template_version=prompt_template_version,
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

    def get(self, request, run_id):
        run = get_object_or_404(
            AIGenerationRun.objects.prefetch_related('candidates'),
            pk=run_id,
        )
        return Response(AIGenerationRunSerializer(run).data, status=status.HTTP_200_OK)


class QuestionVersionListAPIView(APIView):

    def get(self, request):
        queryset = QuestionVersion.objects.prefetch_related('options').order_by('-created_at', '-id')

        workflow_status = request.query_params.get('workflow_status')
        if workflow_status:
            queryset = queryset.filter(workflow_status=workflow_status)

        question_type = request.query_params.get('question_type')
        if question_type:
            queryset = queryset.filter(question_type=question_type)

        difficulty = request.query_params.get('difficulty')
        if difficulty:
            queryset = queryset.filter(difficulty=difficulty)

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

        serializer = QuestionVersionListSerializer(queryset, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)


class QuestionVersionDetailAPIView(APIView):

    def get(self, request, version_id):
        version = get_object_or_404(
            QuestionVersion.objects.prefetch_related('options', 'reviews', 'status_history'),
            pk=version_id,
        )
        return Response(
            QuestionVersionDetailSerializer(version).data,
            status=status.HTTP_200_OK,
        )


class SubmitQuestionVersionForReviewAPIView(APIView):

    def post(self, request, version_id):
        version = get_object_or_404(QuestionVersion, pk=version_id)
        input_serializer = WorkflowCommentInputSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)

        try:
            updated = submit_version_for_review(
                version,
                actor=_resolve_actor(request),
                comment=input_serializer.validated_data.get('comment', ''),
            )
        except QuestionWorkflowStateError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)

        updated = QuestionVersion.objects.prefetch_related(
            'options', 'reviews', 'status_history',
        ).get(pk=updated.pk)
        return Response(QuestionVersionDetailSerializer(updated).data, status=status.HTTP_200_OK)


class ReviewQuestionVersionAPIView(APIView):

    def post(self, request, version_id):
        version = get_object_or_404(QuestionVersion, pk=version_id)
        input_serializer = QuestionReviewInputSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        validated = input_serializer.validated_data

        reviewer = _resolve_actor(request)
        if reviewer is None:
            reviewer_id = validated.get('reviewer_id')
            if reviewer_id is None:
                return Response(
                    {
                        'detail': (
                            'Reviewer wajib diisi (login atau kirim reviewer_id '
                            'untuk local development).'
                        ),
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )
            reviewer = User.objects.filter(pk=reviewer_id).first()
            if reviewer is None:
                return Response(
                    {'detail': 'Reviewer tidak ditemukan.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        scores = {field: validated.get(field) for field in SCORE_FIELDS}

        try:
            review, updated = review_question_version(
                version,
                reviewer=reviewer,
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

    def post(self, request, version_id):
        version = get_object_or_404(QuestionVersion, pk=version_id)
        input_serializer = WorkflowCommentInputSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)

        try:
            updated = publish_question_version(
                version,
                actor=_resolve_actor(request),
                comment=input_serializer.validated_data.get('comment', ''),
            )
        except QuestionWorkflowStateError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)

        updated = QuestionVersion.objects.prefetch_related(
            'options', 'reviews', 'status_history',
        ).get(pk=updated.pk)
        return Response(QuestionVersionDetailSerializer(updated).data, status=status.HTTP_200_OK)


class RetireQuestionVersionAPIView(APIView):

    def post(self, request, version_id):
        version = get_object_or_404(QuestionVersion, pk=version_id)
        input_serializer = WorkflowCommentInputSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)

        try:
            updated = retire_question_version(
                version,
                actor=_resolve_actor(request),
                comment=input_serializer.validated_data.get('comment', ''),
            )
        except QuestionWorkflowStateError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)

        updated = QuestionVersion.objects.prefetch_related(
            'options', 'reviews', 'status_history',
        ).get(pk=updated.pk)
        return Response(QuestionVersionDetailSerializer(updated).data, status=status.HTTP_200_OK)
