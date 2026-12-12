from django.contrib.auth import get_user_model
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils.text import slugify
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
from config.permissions import (
    IsAdminRole,
    IsInternalStaff,
    IsParticipantOrAdmin,
    IsReviewerOrAdmin,
    can_access_attempt,
    is_admin_user,
)
from config.tasks import dispatch_background_task, is_async_mode_enabled
from exams.models import AssessmentRevision, Exam
from profiling.services import serialize_attempt_dimension_profile

from .asset_service import (
    AssetNotFoundError,
    AssetPlayLimitExceededError,
    record_attempt_asset_play,
)
from .dashboard_service import build_participant_dashboard_summary
from .diagnostics import build_attempt_diagnostics
from .distribution_service import build_exam_score_distribution
from .export_service import build_exam_scores_csv
from .models import AssessmentAnalysisRun, Attempt, AttemptResponse, AttemptScore
from .proctor_service import record_attempt_heartbeat
from .proctoring_service import (
    build_exam_proctoring_summary,
    extract_client_ip,
    record_proctoring_event,
)
from .section_service import (
    SectionNavigationError,
    advance_attempt_section,
    sync_attempt_section_progress,
)
from .serializers import (
    AssessmentAnalysisRunSerializer,
    AttemptAssetSnapshotSerializer,
    AttemptProctoringEventSerializer,
    AttemptQuestionSnapshotSerializer,
    AttemptResponseSavedSerializer,
    AttemptScoreSerializer,
    AttemptSectionAdvanceResponseSerializer,
    AttemptSectionScoreSerializer,
    AttemptSerializer,
    CreateAnalysisRunInputSerializer,
    ExamProctoringSummaryItemSerializer,
    ExamScoreDistributionSerializer,
    GradedAttemptResponseSerializer,
    ManualGradeInputSerializer,
    MyAttemptHistorySerializer,
    ProctoringEventInputSerializer,
    ProctoringEventRecordResponseSerializer,
    SaveAttemptResponseInputSerializer,
    StartAttemptInputSerializer,
)
from .services import (
    AttemptActiveExistsError,
    AttemptForbiddenError,
    AttemptStateError,
    AttemptValidationError,
    calculate_ctt_analysis,
    grade_attempt_response,
    save_attempt_response,
    score_attempt,
    start_or_resume_attempt,
    submit_attempt,
    sync_attempt_expiration,
)


def _get_authorized_attempt(request, attempt_id, *, select_related=()):
    queryset = Attempt.objects.all()
    if select_related:
        queryset = queryset.select_related(*select_related)
    attempt = get_object_or_404(queryset, id=attempt_id)
    if not can_access_attempt(request.user, attempt):
        return None, Response(
            {'detail': 'Anda tidak memiliki izin mengakses attempt ini.'},
            status=status.HTTP_403_FORBIDDEN,
        )
    return attempt, None


class ParticipantDashboardSummaryAPIView(APIView):
    permission_classes = [IsParticipantOrAdmin]

    @extend_schema(responses={200: dict})
    def get(self, request):
        return Response(
            build_participant_dashboard_summary(request.user),
            status=status.HTTP_200_OK,
        )


PaginatedMyAttemptHistorySerializer = paginated_serializer_class(
    MyAttemptHistorySerializer,
    'PaginatedMyAttemptHistory',
)


class MyAttemptHistoryAPIView(APIView):
    permission_classes = [IsParticipantOrAdmin]

    @extend_schema(
        parameters=[
            *PAGINATION_OPENAPI_PARAMETERS,
            OpenApiParameter(name='status', type=str, required=False),
            OpenApiParameter(name='search', type=str, required=False),
        ],
        responses=PaginatedMyAttemptHistorySerializer,
    )
    def get(self, request):
        attempts = (
            Attempt.objects
            .filter(participant_id=request.user.id)
            .select_related('exam', 'exam__category', 'score_summary')
            .order_by('-started_at', '-id')
        )
        attempt_status = request.query_params.get('status', '').strip().upper()
        if attempt_status:
            attempts = attempts.filter(status=attempt_status)
        search = request.query_params.get('search', '').strip()
        if search:
            attempts = attempts.filter(exam__title__icontains=search)
        return paginate_response(
            request,
            attempts,
            MyAttemptHistorySerializer,
            view=self,
        )


class StartAttemptAPIView(APIView):
    permission_classes = [IsParticipantOrAdmin]

    @extend_schema(
        request=StartAttemptInputSerializer,
        responses={200: AttemptSerializer, 201: AttemptSerializer},
    )
    def post(self, request, exam_id):
        try:
            exam = Exam.objects.get(
                id=exam_id,
                is_active=True,
            )
        except Exam.DoesNotExist:
            return Response(
                {'detail': 'Exam tidak ditemukan atau tidak aktif.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        input_serializer = StartAttemptInputSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        validated = input_serializer.validated_data

        if is_admin_user(request.user):
            explicit_pid = validated.get('participant_id')
            if explicit_pid is not None:
                User = get_user_model()
                if not User.objects.filter(pk=explicit_pid).exists():
                    return Response(
                        {'detail': f'Peserta dengan ID #{explicit_pid} tidak ditemukan.'},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                participant_id = explicit_pid
            else:
                participant_id = request.user.id
        else:
            participant_id = request.user.id

        try:
            attempt, created = start_or_resume_attempt(
                exam,
                participant_id=participant_id,
                user=request.user,
                access_token=validated.get('access_token', ''),
                session_id=validated.get('session_id'),
                resume_if_active=validated.get('resume_if_active', False),
            )
        except AttemptForbiddenError as exc:
            return Response(
                {'detail': str(exc)},
                status=status.HTTP_403_FORBIDDEN,
            )
        except AttemptActiveExistsError as exc:
            return Response(
                {
                    'detail': str(exc),
                    'active_attempt_id': exc.active_attempt.id,
                    'attempt': AttemptSerializer(exc.active_attempt).data,
                },
                status=status.HTTP_409_CONFLICT,
            )
        except AttemptStateError as exc:
            return Response(
                {'detail': str(exc)},
                status=status.HTTP_409_CONFLICT,
            )

        serializer = AttemptSerializer(attempt)
        return Response(
            serializer.data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


class AttemptDetailAPIView(APIView):
    permission_classes = [IsParticipantOrAdmin]

    @extend_schema(responses=AttemptSerializer)
    def get(self, request, attempt_id):
        attempt, forbidden = _get_authorized_attempt(
            request,
            attempt_id,
            select_related=('exam', 'assessment_revision'),
        )
        if forbidden is not None:
            return forbidden

        attempt = sync_attempt_expiration(attempt)
        sync_attempt_section_progress(attempt)
        serializer = AttemptSerializer(attempt)
        return Response(serializer.data, status=status.HTTP_200_OK)


class AttemptAdvanceSectionAPIView(APIView):
    permission_classes = [IsParticipantOrAdmin]

    @extend_schema(
        request=None,
        responses={200: AttemptSectionAdvanceResponseSerializer},
    )
    def post(self, request, attempt_id: int, section_id: int):
        attempt, forbidden = _get_authorized_attempt(request, attempt_id)
        if forbidden is not None:
            return forbidden

        try:
            result = advance_attempt_section(attempt, section_id)
        except (AttemptStateError, SectionNavigationError) as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        return Response(result, status=status.HTTP_200_OK)


class ExamScoreDistributionAPIView(APIView):
    permission_classes = [IsInternalStaff]

    @extend_schema(
        parameters=[
            OpenApiParameter(name='session_id', type=int, required=False),
            OpenApiParameter(name='bins', type=int, required=False),
        ],
        responses={200: ExamScoreDistributionSerializer},
    )
    def get(self, request, exam_id: int):
        exam = get_object_or_404(Exam, pk=exam_id)
        raw_session = request.query_params.get('session_id', '').strip()
        session_id = int(raw_session) if raw_session.isdigit() else None
        raw_bins = request.query_params.get('bins', '').strip()
        bin_count = int(raw_bins) if raw_bins.isdigit() else 10
        data = build_exam_score_distribution(
            exam,
            session_id=session_id,
            bin_count=bin_count,
        )
        return Response(data, status=status.HTTP_200_OK)


class AttemptHeartbeatAPIView(APIView):
    permission_classes = [IsParticipantOrAdmin]

    @extend_schema(request=None, responses={200: AttemptSerializer})
    def post(self, request, attempt_id):
        attempt, forbidden = _get_authorized_attempt(request, attempt_id)
        if forbidden is not None:
            return forbidden

        updated = record_attempt_heartbeat(attempt)
        return Response(AttemptSerializer(updated).data, status=status.HTTP_200_OK)


class AttemptQuestionListAPIView(APIView):
    permission_classes = [IsParticipantOrAdmin]

    @extend_schema(responses=AttemptQuestionSnapshotSerializer(many=True))
    def get(self, request, attempt_id):
        attempt, forbidden = _get_authorized_attempt(
            request,
            attempt_id,
            select_related=('assessment_revision',),
        )
        if forbidden is not None:
            return forbidden

        attempt = sync_attempt_expiration(attempt)
        if not attempt.assessment_revision_id:
            return Response(
                {'detail': 'Attempt belum memiliki assessment revision.'},
                status=status.HTTP_409_CONFLICT,
            )

        all_items = list(
            attempt.assessment_revision.items
            .select_related('section', 'stimulus')
            .prefetch_related('options', 'assets', 'stimulus__assets')
            .order_by('question_order')
        )
        item_orders = list(attempt.item_orders.order_by('display_order'))
        display_order_by_item = {}
        option_order_by_item = {}

        if item_orders:
            items_by_id = {item.id: item for item in all_items}
            ordered_items = []
            for row in item_orders:
                item = items_by_id.get(row.item_id)
                if item is not None:
                    ordered_items.append(item)
                    display_order_by_item[item.id] = row.display_order
                    if row.option_order_ids:
                        option_order_by_item[item.id] = row.option_order_ids
            items = ordered_items
        else:
            items = all_items

        responses_by_item = {
            response.item_id: response
            for response in attempt.responses.prefetch_related('selected_options')
        }
        play_counts_by_asset = dict(
            attempt.asset_play_logs.values_list('asset_id', 'play_count')
        )
        serializer = AttemptQuestionSnapshotSerializer(
            items,
            many=True,
            context={
                'responses_by_item': responses_by_item,
                'display_order_by_item': display_order_by_item,
                'option_order_by_item': option_order_by_item,
                'attempt_seed': attempt.id,
                'play_counts_by_asset': play_counts_by_asset,
            },
        )
        return Response(serializer.data, status=status.HTTP_200_OK)


class AttemptAssetPlayAPIView(APIView):
    permission_classes = [IsParticipantOrAdmin]

    @extend_schema(
        request=None,
        responses={200: AttemptAssetSnapshotSerializer},
    )
    def post(self, request, attempt_id: int, asset_id: int):
        attempt, forbidden = _get_authorized_attempt(request, attempt_id)
        if forbidden is not None:
            return forbidden

        try:
            data = record_attempt_asset_play(attempt, asset_id)
        except AttemptStateError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        except AssetNotFoundError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_404_NOT_FOUND)
        except AssetPlayLimitExceededError as exc:
            return Response(
                {
                    'detail': str(exc),
                    'play_count': exc.play_count,
                    'max_plays': exc.max_plays,
                    'remaining_plays': 0,
                    'can_play': False,
                },
                status=status.HTTP_409_CONFLICT,
            )
        return Response(data, status=status.HTTP_200_OK)


class SaveAttemptResponseAPIView(APIView):
    permission_classes = [IsParticipantOrAdmin]

    def _save(self, request, attempt_id):
        attempt, forbidden = _get_authorized_attempt(request, attempt_id)
        if forbidden is not None:
            return forbidden

        input_serializer = SaveAttemptResponseInputSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        validated = input_serializer.validated_data

        save_kwargs = {'item_id': validated['item_id']}
        for optional_key in (
            'selected_option_id',
            'selected_option_ids',
            'answer_text',
            'matching_answers',
            'is_marked_for_review',
        ):
            if optional_key in validated:
                save_kwargs[optional_key] = validated[optional_key]

        try:
            response = save_attempt_response(attempt, **save_kwargs)
        except AttemptStateError as exc:
            return Response(
                {'detail': str(exc)},
                status=status.HTTP_409_CONFLICT,
            )
        except AttemptValidationError as exc:
            return Response(
                {'detail': str(exc)},
                status=status.HTTP_400_BAD_REQUEST,
            )

        serializer = AttemptResponseSavedSerializer(response)
        return Response(serializer.data, status=status.HTTP_200_OK)

    @extend_schema(
        request=SaveAttemptResponseInputSerializer,
        responses=AttemptResponseSavedSerializer,
    )
    def post(self, request, attempt_id):
        return self._save(request, attempt_id)

    @extend_schema(
        request=SaveAttemptResponseInputSerializer,
        responses=AttemptResponseSavedSerializer,
    )
    def put(self, request, attempt_id):
        return self._save(request, attempt_id)


class SubmitAttemptAPIView(APIView):
    permission_classes = [IsParticipantOrAdmin]

    @extend_schema(request=None, responses=dict)
    def post(self, request, attempt_id):
        attempt, forbidden = _get_authorized_attempt(request, attempt_id)
        if forbidden is not None:
            return forbidden

        try:
            finalized_attempt, score = submit_attempt(attempt)
        except AttemptStateError as exc:
            return Response(
                {'detail': str(exc)},
                status=status.HTTP_409_CONFLICT,
            )

        section_scores = finalized_attempt.section_scores.select_related('section').order_by(
            'section__section_order'
        )
        return Response(
            {
                'attempt': AttemptSerializer(finalized_attempt).data,
                'score': AttemptScoreSerializer(score).data,
                'section_scores': AttemptSectionScoreSerializer(section_scores, many=True).data,
                'dimension_profile': serialize_attempt_dimension_profile(finalized_attempt),
            },
            status=status.HTTP_200_OK,
        )


class AttemptResultAPIView(APIView):
    permission_classes = [IsParticipantOrAdmin]

    @extend_schema(responses=dict)
    def get(self, request, attempt_id):
        attempt, forbidden = _get_authorized_attempt(
            request,
            attempt_id,
            select_related=('exam', 'assessment_revision'),
        )
        if forbidden is not None:
            return forbidden

        attempt = sync_attempt_expiration(attempt)

        if attempt.status == Attempt.Status.IN_PROGRESS:
            return Response(
                {'detail': 'Hasil belum tersedia sebelum attempt disubmit atau kedaluwarsa.'},
                status=status.HTTP_409_CONFLICT,
            )

        if not attempt.exam.show_result_immediately and not is_admin_user(request.user):
            return Response(
                {'detail': 'Hasil ujian belum dirilis oleh penyelenggara.'},
                status=status.HTTP_403_FORBIDDEN,
            )

        if not attempt.assessment_revision_id:
            return Response(
                {'detail': 'Attempt belum memiliki assessment revision.'},
                status=status.HTTP_409_CONFLICT,
            )

        try:
            score = attempt.score_summary
        except AttemptScore.DoesNotExist:
            score = score_attempt(attempt)

        section_scores = attempt.section_scores.select_related('section').order_by(
            'section__section_order'
        )
        items = list(
            attempt.assessment_revision.items
            .select_related(
                'section',
                'question_version',
                'question_version__subject',
                'question_version__topic',
            )
            .prefetch_related('options', 'question_version__competencies')
            .order_by('question_order')
        )
        responses_by_item = {
            response.item_id: response
            for response in attempt.responses.prefetch_related('selected_options')
        }
        allow_explanation = attempt.exam.show_explanation or is_admin_user(request.user)
        diagnostics = build_attempt_diagnostics(items, responses_by_item)

        item_results = []
        for item in items:
            response = responses_by_item.get(item.id)
            qv = item.question_version
            item_results.append({
                'item_id': item.id,
                'question_order': item.question_order,
                'section_code': item.section.code if item.section_id else None,
                'section_name': item.section.name if item.section_id else None,
                'subject_name': (
                    qv.subject.name if qv and qv.subject_id and qv.subject else None
                ),
                'topic_name': (
                    qv.topic.name if qv and qv.topic_id and qv.topic else None
                ),
                'competency_names': (
                    [comp.name for comp in qv.competencies.all()] if qv else []
                ),
                'question_type': item.question_type_snapshot,
                'question_text': item.question_text_snapshot,
                'weight': str(item.weight),
                'selected_option_id': response.selected_option_id if response else None,
                'selected_option_ids': (
                    [opt.id for opt in response.selected_options.all()] if response else []
                ),
                'answer_text': response.answer_text if response else '',
                'matching_answers': response.matching_answers if response else {},
                'correct_matching_pairs': (
                    [
                        {
                            'option_id': opt.id,
                            'prompt': opt.option_text_snapshot,
                            'match_target': opt.match_target_snapshot,
                        }
                        for opt in item.options.all()
                    ]
                    if allow_explanation and item.question_type_snapshot == 'MATCHING'
                    else []
                ),
                'is_marked_for_review': response.is_marked_for_review if response else False,
                'is_correct': response.is_correct if response else None,
                'score': str(response.score) if response else '0.000',
                'graded_at': response.graded_at if response else None,
                'grading_notes': response.grading_notes if response else '',
                'explanation': item.explanation_snapshot if allow_explanation else '',
            })

        return Response(
            {
                'attempt': AttemptSerializer(attempt).data,
                'score': AttemptScoreSerializer(score).data,
                'section_scores': AttemptSectionScoreSerializer(section_scores, many=True).data,
                'subject_diagnostics': diagnostics['subject_diagnostics'],
                'topic_diagnostics': diagnostics['topic_diagnostics'],
                'competency_diagnostics': diagnostics['competency_diagnostics'],
                'dimension_profile': serialize_attempt_dimension_profile(attempt),
                'items': item_results,
            },
            status=status.HTTP_200_OK,
        )


class GradeAttemptResponseAPIView(APIView):
    permission_classes = [IsReviewerOrAdmin]

    @extend_schema(
        request=ManualGradeInputSerializer,
        responses=dict,
    )
    def post(self, request, attempt_id, response_id):
        response_obj = get_object_or_404(
            AttemptResponse,
            pk=response_id,
            attempt_id=attempt_id,
        )
        input_serializer = ManualGradeInputSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        validated = input_serializer.validated_data

        try:
            graded_response, updated_score = grade_attempt_response(
                response_obj,
                grader=request.user,
                score=validated['score'],
                is_correct=validated.get('is_correct'),
                grading_notes=validated.get('grading_notes', ''),
            )
        except AttemptStateError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        except AttemptValidationError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            {
                'response': GradedAttemptResponseSerializer(graded_response).data,
                'score': AttemptScoreSerializer(updated_score).data,
            },
            status=status.HTTP_200_OK,
        )


class CreateCTTAnalysisRunAPIView(APIView):
    permission_classes = [IsAdminRole]

    @extend_schema(
        request=CreateAnalysisRunInputSerializer,
        responses={201: AssessmentAnalysisRunSerializer, 202: AssessmentAnalysisRunSerializer},
    )
    def post(self, request, revision_id):
        revision = get_object_or_404(AssessmentRevision, pk=revision_id)
        input_serializer = CreateAnalysisRunInputSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        attempt_ids = input_serializer.validated_data.get('attempt_ids')
        async_override = input_serializer.validated_data.get('async_mode', None)

        attempts_qs = Attempt.objects.filter(
            assessment_revision=revision,
            status=Attempt.Status.SUBMITTED,
        )
        if attempt_ids is not None:
            attempts_qs = attempts_qs.filter(id__in=attempt_ids)

        run = AssessmentAnalysisRun.objects.create(
            revision=revision,
            created_by=request.user,
        )
        run.attempts.set(attempts_qs)

        if is_async_mode_enabled(async_override):
            dispatch_background_task(
                calculate_ctt_analysis,
                run,
                async_override=True,
            )
            return Response(
                AssessmentAnalysisRunSerializer(run).data,
                status=status.HTTP_202_ACCEPTED,
            )

        try:
            calculate_ctt_analysis(run)
        except ValueError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        run = (
            AssessmentAnalysisRun.objects
            .select_related('reliability')
            .prefetch_related('item_statistics__item', 'distractor_statistics__option')
            .get(pk=run.pk)
        )
        return Response(
            AssessmentAnalysisRunSerializer(run).data,
            status=status.HTTP_201_CREATED,
        )


class CTTAnalysisRunDetailAPIView(APIView):
    permission_classes = [IsInternalStaff]

    @extend_schema(responses=AssessmentAnalysisRunSerializer)
    def get(self, request, run_id):
        run = get_object_or_404(
            AssessmentAnalysisRun.objects
            .select_related('reliability')
            .prefetch_related('item_statistics__item', 'distractor_statistics__option'),
            pk=run_id,
        )
        return Response(
            AssessmentAnalysisRunSerializer(run).data,
            status=status.HTTP_200_OK,
        )


class ExamScoresExportCSVAPIView(APIView):
    permission_classes = [IsInternalStaff]

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name='revision_id',
                type=int,
                required=False,
                description='Filter rekap nilai berdasarkan ID assessment revision tertentu.',
            ),
        ],
        responses={200: OpenApiTypes.BINARY},
    )
    def get(self, request, exam_id):
        exam = get_object_or_404(Exam, pk=exam_id)
        revision_raw = request.query_params.get('revision_id', '').strip()
        revision_id = int(revision_raw) if revision_raw.isdigit() else None

        csv_content = build_exam_scores_csv(exam=exam, revision_id=revision_id)
        safe_name = slugify(exam.title)[:60] or f'exam-{exam.id}'
        response = HttpResponse(csv_content, content_type='text/csv; charset=utf-8')
        response['Content-Disposition'] = (
            f'attachment; filename="rekap_nilai_{safe_name}.csv"'
        )
        return response


class AttemptProctoringEventListCreateAPIView(APIView):
    permission_classes = [IsParticipantOrAdmin]

    @extend_schema(responses={200: AttemptProctoringEventSerializer(many=True)})
    def get(self, request, attempt_id):
        attempt = get_object_or_404(Attempt, pk=attempt_id)
        is_staff = IsInternalStaff().has_permission(request, self)
        if not is_staff and not can_access_attempt(request.user, attempt):
            return Response(
                {'detail': 'Anda tidak memiliki izin mengakses log integritas attempt ini.'},
                status=status.HTTP_403_FORBIDDEN,
            )
        events = attempt.proctoring_events.all()[:100]
        return Response(AttemptProctoringEventSerializer(events, many=True).data)

    @extend_schema(
        request=ProctoringEventInputSerializer,
        responses={201: ProctoringEventRecordResponseSerializer},
    )
    def post(self, request, attempt_id):
        attempt, forbidden = _get_authorized_attempt(request, attempt_id, select_related=('exam',))
        if forbidden is not None:
            return forbidden

        serializer = ProctoringEventInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        validated = serializer.validated_data

        result = record_proctoring_event(
            attempt=attempt,
            event_type=validated['event_type'],
            client_session_id=validated.get('client_session_id', ''),
            metadata=validated.get('metadata', {}),
            ip_address=extract_client_ip(request),
            user_agent=request.META.get('HTTP_USER_AGENT', ''),
        )
        return Response(
            ProctoringEventRecordResponseSerializer(result).data,
            status=status.HTTP_201_CREATED,
        )


PaginatedExamProctoringSummarySerializer = paginated_serializer_class(
    ExamProctoringSummaryItemSerializer,
    'PaginatedExamProctoringSummary',
)


class ExamProctoringSummaryAPIView(APIView):
    permission_classes = [IsInternalStaff]

    @extend_schema(
        parameters=[
            *PAGINATION_OPENAPI_PARAMETERS,
            OpenApiParameter(name='search', type=str, required=False),
        ],
        responses={200: PaginatedExamProctoringSummarySerializer},
    )
    def get(self, request, exam_id):
        exam = get_object_or_404(Exam, pk=exam_id)
        summary = build_exam_proctoring_summary(exam=exam)
        search = request.query_params.get('search', '').strip().lower()
        if search:
            summary = [
                row
                for row in summary
                if search in f"{row.get('username', '')} {row.get('email', '')}".lower()
            ]
        return paginate_response(
            request,
            summary,
            ExamProctoringSummaryItemSerializer,
            view=self,
        )
