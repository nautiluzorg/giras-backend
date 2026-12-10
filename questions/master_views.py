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
from config.permissions import IsAdminRole, IsAuthorOrAdmin, IsInternalStaff

from .master_serializers import (
    CompetencyMasterSerializer,
    LearningIndicatorMasterSerializer,
    LearningObjectiveMasterSerializer,
    QuestionBankMasterSerializer,
    QuestionSourceMasterSerializer,
    QuestionStimulusMasterSerializer,
    SubjectMasterSerializer,
    SubtopicMasterSerializer,
    TagMasterSerializer,
    TopicMasterSerializer,
)
from .models import (
    Competency,
    LearningIndicator,
    LearningObjective,
    QuestionBank,
    QuestionSource,
    QuestionStimulus,
    Subject,
    Subtopic,
    Tag,
    Topic,
)


class _BaseMasterListCreateAPIView(APIView):
    model = None
    serializer_class = None
    write_permission_class = IsAdminRole
    search_fields: tuple[str, ...] = ('name',)
    has_is_active: bool = True
    select_related_fields: tuple[str, ...] = ()
    prefetch_related_fields: tuple[str, ...] = ()
    ordering_fields: tuple[str, ...] = ('id',)

    def get_permissions(self):
        if self.request.method == 'POST':
            return [self.write_permission_class()]
        return [IsInternalStaff()]

    def get_queryset(self, request):
        qs = self.model.objects.all()
        if self.select_related_fields:
            qs = qs.select_related(*self.select_related_fields)
        if self.prefetch_related_fields:
            qs = qs.prefetch_related(*self.prefetch_related_fields)

        if self.has_is_active:
            is_active = (request.query_params.get('is_active') or '').strip().lower()
            if is_active in {'true', '1'}:
                qs = qs.filter(is_active=True)
            elif is_active in {'false', '0'}:
                qs = qs.filter(is_active=False)

        search = (request.query_params.get('search') or '').strip()
        if search and self.search_fields:
            query = Q()
            for field in self.search_fields:
                query |= Q(**{f'{field}__icontains': search})
            qs = qs.filter(query)

        return qs.order_by(*self.ordering_fields)

    def perform_create(self, serializer, request):
        return serializer.save()

    def _list(self, request):
        qs = self.get_queryset(request)
        return paginate_response(request, qs, self.serializer_class, view=self)

    def _create(self, request):
        serializer = self.serializer_class(data=request.data)
        serializer.is_valid(raise_exception=True)
        instance = self.perform_create(serializer, request)
        return Response(self.serializer_class(instance).data, status=status.HTTP_201_CREATED)


class _BaseMasterDetailAPIView(APIView):
    model = None
    serializer_class = None
    write_permission_class = IsAdminRole
    select_related_fields: tuple[str, ...] = ()
    prefetch_related_fields: tuple[str, ...] = ()

    def get_permissions(self):
        if self.request.method == 'PATCH':
            return [self.write_permission_class()]
        return [IsInternalStaff()]

    def _get_object(self, pk):
        qs = self.model.objects.all()
        if self.select_related_fields:
            qs = qs.select_related(*self.select_related_fields)
        if self.prefetch_related_fields:
            qs = qs.prefetch_related(*self.prefetch_related_fields)
        return get_object_or_404(qs, pk=pk)

    def _retrieve(self, request, pk):
        instance = self._get_object(pk)
        return Response(self.serializer_class(instance).data, status=status.HTTP_200_OK)

    def _partial_update(self, request, pk):
        instance = self._get_object(pk)
        serializer = self.serializer_class(instance, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        updated = serializer.save()
        return Response(self.serializer_class(updated).data, status=status.HTTP_200_OK)


PaginatedSubjectSerializer = paginated_serializer_class(
    SubjectMasterSerializer, 'PaginatedSubjectMasterList',
)
PaginatedTopicSerializer = paginated_serializer_class(
    TopicMasterSerializer, 'PaginatedTopicMasterList',
)
PaginatedSubtopicSerializer = paginated_serializer_class(
    SubtopicMasterSerializer, 'PaginatedSubtopicMasterList',
)
PaginatedCompetencySerializer = paginated_serializer_class(
    CompetencyMasterSerializer, 'PaginatedCompetencyMasterList',
)
PaginatedLearningObjectiveSerializer = paginated_serializer_class(
    LearningObjectiveMasterSerializer, 'PaginatedLearningObjectiveMasterList',
)
PaginatedLearningIndicatorSerializer = paginated_serializer_class(
    LearningIndicatorMasterSerializer, 'PaginatedLearningIndicatorMasterList',
)
PaginatedQuestionSourceSerializer = paginated_serializer_class(
    QuestionSourceMasterSerializer, 'PaginatedQuestionSourceMasterList',
)
PaginatedTagSerializer = paginated_serializer_class(
    TagMasterSerializer, 'PaginatedTagMasterList',
)
PaginatedQuestionStimulusSerializer = paginated_serializer_class(
    QuestionStimulusMasterSerializer, 'PaginatedQuestionStimulusMasterList',
)
PaginatedQuestionBankSerializer = paginated_serializer_class(
    QuestionBankMasterSerializer, 'PaginatedQuestionBankMasterList',
)


class MasterSubjectListCreateAPIView(_BaseMasterListCreateAPIView):
    model = Subject
    serializer_class = SubjectMasterSerializer
    search_fields = ('code', 'name', 'description')
    prefetch_related_fields = ('categories', 'education_levels')
    ordering_fields = ('name', 'id')

    @extend_schema(
        operation_id='master_subjects_list',
        parameters=[
            *PAGINATION_OPENAPI_PARAMETERS,
            OpenApiParameter(name='is_active', type=bool, required=False),
            OpenApiParameter(name='search', type=str, required=False),
        ],
        responses={200: PaginatedSubjectSerializer},
    )
    def get(self, request):
        return self._list(request)

    @extend_schema(
        operation_id='master_subjects_create',
        request=SubjectMasterSerializer,
        responses={201: SubjectMasterSerializer},
    )
    def post(self, request):
        return self._create(request)


class MasterSubjectDetailAPIView(_BaseMasterDetailAPIView):
    model = Subject
    serializer_class = SubjectMasterSerializer
    prefetch_related_fields = ('categories', 'education_levels')

    @extend_schema(operation_id='master_subjects_detail', responses={200: SubjectMasterSerializer})
    def get(self, request, pk):
        return self._retrieve(request, pk)

    @extend_schema(
        operation_id='master_subjects_update',
        request=SubjectMasterSerializer,
        responses={200: SubjectMasterSerializer},
    )
    def patch(self, request, pk):
        return self._partial_update(request, pk)


class MasterTopicListCreateAPIView(_BaseMasterListCreateAPIView):
    model = Topic
    serializer_class = TopicMasterSerializer
    search_fields = ('code', 'name', 'description', 'subject__name')
    select_related_fields = ('subject',)
    ordering_fields = ('subject_id', 'name', 'id')

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        subject_id = (request.query_params.get('subject_id') or '').strip()
        if subject_id.isdigit():
            qs = qs.filter(subject_id=int(subject_id))
        return qs

    @extend_schema(
        operation_id='master_topics_list',
        parameters=[
            *PAGINATION_OPENAPI_PARAMETERS,
            OpenApiParameter(name='subject_id', type=int, required=False),
            OpenApiParameter(name='is_active', type=bool, required=False),
            OpenApiParameter(name='search', type=str, required=False),
        ],
        responses={200: PaginatedTopicSerializer},
    )
    def get(self, request):
        return self._list(request)

    @extend_schema(
        operation_id='master_topics_create',
        request=TopicMasterSerializer,
        responses={201: TopicMasterSerializer},
    )
    def post(self, request):
        return self._create(request)


class MasterTopicDetailAPIView(_BaseMasterDetailAPIView):
    model = Topic
    serializer_class = TopicMasterSerializer
    select_related_fields = ('subject',)

    @extend_schema(operation_id='master_topics_detail', responses={200: TopicMasterSerializer})
    def get(self, request, pk):
        return self._retrieve(request, pk)

    @extend_schema(
        operation_id='master_topics_update',
        request=TopicMasterSerializer,
        responses={200: TopicMasterSerializer},
    )
    def patch(self, request, pk):
        return self._partial_update(request, pk)


class MasterSubtopicListCreateAPIView(_BaseMasterListCreateAPIView):
    model = Subtopic
    serializer_class = SubtopicMasterSerializer
    search_fields = ('code', 'name', 'description', 'topic__name')
    select_related_fields = ('topic',)
    ordering_fields = ('topic_id', 'name', 'id')

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        topic_id = (request.query_params.get('topic_id') or '').strip()
        if topic_id.isdigit():
            qs = qs.filter(topic_id=int(topic_id))
        return qs

    @extend_schema(
        operation_id='master_subtopics_list',
        parameters=[
            *PAGINATION_OPENAPI_PARAMETERS,
            OpenApiParameter(name='topic_id', type=int, required=False),
            OpenApiParameter(name='is_active', type=bool, required=False),
            OpenApiParameter(name='search', type=str, required=False),
        ],
        responses={200: PaginatedSubtopicSerializer},
    )
    def get(self, request):
        return self._list(request)

    @extend_schema(
        operation_id='master_subtopics_create',
        request=SubtopicMasterSerializer,
        responses={201: SubtopicMasterSerializer},
    )
    def post(self, request):
        return self._create(request)


class MasterSubtopicDetailAPIView(_BaseMasterDetailAPIView):
    model = Subtopic
    serializer_class = SubtopicMasterSerializer
    select_related_fields = ('topic',)

    @extend_schema(operation_id='master_subtopics_detail', responses={200: SubtopicMasterSerializer})
    def get(self, request, pk):
        return self._retrieve(request, pk)

    @extend_schema(
        operation_id='master_subtopics_update',
        request=SubtopicMasterSerializer,
        responses={200: SubtopicMasterSerializer},
    )
    def patch(self, request, pk):
        return self._partial_update(request, pk)


class MasterCompetencyListCreateAPIView(_BaseMasterListCreateAPIView):
    model = Competency
    serializer_class = CompetencyMasterSerializer
    search_fields = ('code', 'name', 'description')
    ordering_fields = ('name', 'id')

    @extend_schema(
        operation_id='master_competencies_list',
        parameters=[
            *PAGINATION_OPENAPI_PARAMETERS,
            OpenApiParameter(name='is_active', type=bool, required=False),
            OpenApiParameter(name='search', type=str, required=False),
        ],
        responses={200: PaginatedCompetencySerializer},
    )
    def get(self, request):
        return self._list(request)

    @extend_schema(
        operation_id='master_competencies_create',
        request=CompetencyMasterSerializer,
        responses={201: CompetencyMasterSerializer},
    )
    def post(self, request):
        return self._create(request)


class MasterCompetencyDetailAPIView(_BaseMasterDetailAPIView):
    model = Competency
    serializer_class = CompetencyMasterSerializer

    @extend_schema(
        operation_id='master_competencies_detail',
        responses={200: CompetencyMasterSerializer},
    )
    def get(self, request, pk):
        return self._retrieve(request, pk)

    @extend_schema(
        operation_id='master_competencies_update',
        request=CompetencyMasterSerializer,
        responses={200: CompetencyMasterSerializer},
    )
    def patch(self, request, pk):
        return self._partial_update(request, pk)


class MasterLearningObjectiveListCreateAPIView(_BaseMasterListCreateAPIView):
    model = LearningObjective
    serializer_class = LearningObjectiveMasterSerializer
    search_fields = ('code', 'name', 'description')
    ordering_fields = ('code', 'id')

    @extend_schema(
        operation_id='master_learning_objectives_list',
        parameters=[
            *PAGINATION_OPENAPI_PARAMETERS,
            OpenApiParameter(name='is_active', type=bool, required=False),
            OpenApiParameter(name='search', type=str, required=False),
        ],
        responses={200: PaginatedLearningObjectiveSerializer},
    )
    def get(self, request):
        return self._list(request)

    @extend_schema(
        operation_id='master_learning_objectives_create',
        request=LearningObjectiveMasterSerializer,
        responses={201: LearningObjectiveMasterSerializer},
    )
    def post(self, request):
        return self._create(request)


class MasterLearningObjectiveDetailAPIView(_BaseMasterDetailAPIView):
    model = LearningObjective
    serializer_class = LearningObjectiveMasterSerializer

    @extend_schema(
        operation_id='master_learning_objectives_detail',
        responses={200: LearningObjectiveMasterSerializer},
    )
    def get(self, request, pk):
        return self._retrieve(request, pk)

    @extend_schema(
        operation_id='master_learning_objectives_update',
        request=LearningObjectiveMasterSerializer,
        responses={200: LearningObjectiveMasterSerializer},
    )
    def patch(self, request, pk):
        return self._partial_update(request, pk)


class MasterLearningIndicatorListCreateAPIView(_BaseMasterListCreateAPIView):
    model = LearningIndicator
    serializer_class = LearningIndicatorMasterSerializer
    search_fields = ('code', 'name', 'description', 'objective__code')
    select_related_fields = ('objective',)
    ordering_fields = ('code', 'id')

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        objective_id = (request.query_params.get('objective_id') or '').strip()
        if objective_id.isdigit():
            qs = qs.filter(objective_id=int(objective_id))
        return qs

    @extend_schema(
        operation_id='master_learning_indicators_list',
        parameters=[
            *PAGINATION_OPENAPI_PARAMETERS,
            OpenApiParameter(name='objective_id', type=int, required=False),
            OpenApiParameter(name='is_active', type=bool, required=False),
            OpenApiParameter(name='search', type=str, required=False),
        ],
        responses={200: PaginatedLearningIndicatorSerializer},
    )
    def get(self, request):
        return self._list(request)

    @extend_schema(
        operation_id='master_learning_indicators_create',
        request=LearningIndicatorMasterSerializer,
        responses={201: LearningIndicatorMasterSerializer},
    )
    def post(self, request):
        return self._create(request)


class MasterLearningIndicatorDetailAPIView(_BaseMasterDetailAPIView):
    model = LearningIndicator
    serializer_class = LearningIndicatorMasterSerializer
    select_related_fields = ('objective',)

    @extend_schema(
        operation_id='master_learning_indicators_detail',
        responses={200: LearningIndicatorMasterSerializer},
    )
    def get(self, request, pk):
        return self._retrieve(request, pk)

    @extend_schema(
        operation_id='master_learning_indicators_update',
        request=LearningIndicatorMasterSerializer,
        responses={200: LearningIndicatorMasterSerializer},
    )
    def patch(self, request, pk):
        return self._partial_update(request, pk)


class MasterQuestionSourceListCreateAPIView(_BaseMasterListCreateAPIView):
    model = QuestionSource
    serializer_class = QuestionSourceMasterSerializer
    write_permission_class = IsAuthorOrAdmin
    has_is_active = False
    search_fields = ('name', 'rights_owner', 'license_type', 'citation')
    ordering_fields = ('name', 'id')

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        source_type = (request.query_params.get('source_type') or '').strip()
        if source_type:
            qs = qs.filter(source_type__iexact=source_type)
        return qs

    @extend_schema(
        operation_id='master_question_sources_list',
        parameters=[
            *PAGINATION_OPENAPI_PARAMETERS,
            OpenApiParameter(name='source_type', type=str, required=False),
            OpenApiParameter(name='search', type=str, required=False),
        ],
        responses={200: PaginatedQuestionSourceSerializer},
    )
    def get(self, request):
        return self._list(request)

    @extend_schema(
        operation_id='master_question_sources_create',
        request=QuestionSourceMasterSerializer,
        responses={201: QuestionSourceMasterSerializer},
    )
    def post(self, request):
        return self._create(request)


class MasterQuestionSourceDetailAPIView(_BaseMasterDetailAPIView):
    model = QuestionSource
    serializer_class = QuestionSourceMasterSerializer
    write_permission_class = IsAuthorOrAdmin

    @extend_schema(
        operation_id='master_question_sources_detail',
        responses={200: QuestionSourceMasterSerializer},
    )
    def get(self, request, pk):
        return self._retrieve(request, pk)

    @extend_schema(
        operation_id='master_question_sources_update',
        request=QuestionSourceMasterSerializer,
        responses={200: QuestionSourceMasterSerializer},
    )
    def patch(self, request, pk):
        return self._partial_update(request, pk)


class MasterTagListCreateAPIView(_BaseMasterListCreateAPIView):
    model = Tag
    serializer_class = TagMasterSerializer
    write_permission_class = IsAuthorOrAdmin
    has_is_active = False
    search_fields = ('name', 'slug')
    ordering_fields = ('name', 'id')

    @extend_schema(
        operation_id='master_tags_list',
        parameters=[
            *PAGINATION_OPENAPI_PARAMETERS,
            OpenApiParameter(name='search', type=str, required=False),
        ],
        responses={200: PaginatedTagSerializer},
    )
    def get(self, request):
        return self._list(request)

    @extend_schema(
        operation_id='master_tags_create',
        request=TagMasterSerializer,
        responses={201: TagMasterSerializer},
    )
    def post(self, request):
        return self._create(request)


class MasterTagDetailAPIView(_BaseMasterDetailAPIView):
    model = Tag
    serializer_class = TagMasterSerializer
    write_permission_class = IsAuthorOrAdmin

    @extend_schema(operation_id='master_tags_detail', responses={200: TagMasterSerializer})
    def get(self, request, pk):
        return self._retrieve(request, pk)

    @extend_schema(
        operation_id='master_tags_update',
        request=TagMasterSerializer,
        responses={200: TagMasterSerializer},
    )
    def patch(self, request, pk):
        return self._partial_update(request, pk)


class MasterQuestionStimulusListCreateAPIView(_BaseMasterListCreateAPIView):
    model = QuestionStimulus
    serializer_class = QuestionStimulusMasterSerializer
    write_permission_class = IsAuthorOrAdmin
    has_is_active = False
    search_fields = ('title', 'content')
    select_related_fields = ('source', 'created_by')
    ordering_fields = ('-created_at', '-id')

    def perform_create(self, serializer, request):
        return serializer.save(created_by=request.user)

    @extend_schema(
        operation_id='master_stimuli_list',
        parameters=[
            *PAGINATION_OPENAPI_PARAMETERS,
            OpenApiParameter(name='search', type=str, required=False),
        ],
        responses={200: PaginatedQuestionStimulusSerializer},
    )
    def get(self, request):
        return self._list(request)

    @extend_schema(
        operation_id='master_stimuli_create',
        request=QuestionStimulusMasterSerializer,
        responses={201: QuestionStimulusMasterSerializer},
    )
    def post(self, request):
        return self._create(request)


class MasterQuestionStimulusDetailAPIView(_BaseMasterDetailAPIView):
    model = QuestionStimulus
    serializer_class = QuestionStimulusMasterSerializer
    write_permission_class = IsAuthorOrAdmin
    select_related_fields = ('source', 'created_by')

    @extend_schema(
        operation_id='master_stimuli_detail',
        responses={200: QuestionStimulusMasterSerializer},
    )
    def get(self, request, pk):
        return self._retrieve(request, pk)

    @extend_schema(
        operation_id='master_stimuli_update',
        request=QuestionStimulusMasterSerializer,
        responses={200: QuestionStimulusMasterSerializer},
    )
    def patch(self, request, pk):
        return self._partial_update(request, pk)


class MasterQuestionBankListCreateAPIView(_BaseMasterListCreateAPIView):
    model = QuestionBank
    serializer_class = QuestionBankMasterSerializer
    search_fields = ('code', 'name', 'description')
    select_related_fields = ('owner',)
    prefetch_related_fields = ('categories',)
    ordering_fields = ('name', 'id')

    def perform_create(self, serializer, request):
        if not serializer.validated_data.get('owner'):
            return serializer.save(owner=request.user)
        return serializer.save()

    @extend_schema(
        operation_id='master_question_banks_list',
        parameters=[
            *PAGINATION_OPENAPI_PARAMETERS,
            OpenApiParameter(name='is_active', type=bool, required=False),
            OpenApiParameter(name='search', type=str, required=False),
        ],
        responses={200: PaginatedQuestionBankSerializer},
    )
    def get(self, request):
        return self._list(request)

    @extend_schema(
        operation_id='master_question_banks_create',
        request=QuestionBankMasterSerializer,
        responses={201: QuestionBankMasterSerializer},
    )
    def post(self, request):
        return self._create(request)


class MasterQuestionBankDetailAPIView(_BaseMasterDetailAPIView):
    model = QuestionBank
    serializer_class = QuestionBankMasterSerializer
    select_related_fields = ('owner',)
    prefetch_related_fields = ('categories',)

    @extend_schema(
        operation_id='master_question_banks_detail',
        responses={200: QuestionBankMasterSerializer},
    )
    def get(self, request, pk):
        return self._retrieve(request, pk)

    @extend_schema(
        operation_id='master_question_banks_update',
        request=QuestionBankMasterSerializer,
        responses={200: QuestionBankMasterSerializer},
    )
    def patch(self, request, pk):
        return self._partial_update(request, pk)
