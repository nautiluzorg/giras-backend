from django.db.models import Q
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers, status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.serializers import UserProfileResponseSerializer
from attempts.serializers import AttemptSerializer
from config.pagination import (
    PAGINATION_OPENAPI_PARAMETERS,
    paginate_response,
    paginated_serializer_class,
)
from config.permissions import is_admin_user
from config.throttles import LoginRateThrottle
from exams.models import Exam, ExamSession
from organizations.models import Organization
from organizations.permissions import IsOrgHRStaff

from .invitation_service import (
    InvitationAuthRequiredError,
    InvitationStateError,
    create_invitations,
    inspect_public_invitation,
    resend_invitation,
    revoke_invitation,
    start_invitation_attempt,
    sync_invitation_status,
)
from .models import AssessmentInvitation, CandidateApplication, JobRequisition, RecruitmentStage
from .services import CorporateError


class AssessmentInvitationSerializer(serializers.ModelSerializer):
    status_label = serializers.CharField(source='get_status_display', read_only=True)
    candidate_name = serializers.CharField(source='application.full_name', read_only=True)
    candidate_email = serializers.EmailField(source='application.email', read_only=True)
    stage_name = serializers.CharField(source='stage.name', read_only=True)
    stage_order = serializers.IntegerField(source='stage.stage_order', read_only=True)
    exam_title = serializers.CharField(source='exam.title', read_only=True)
    attempt_status = serializers.CharField(source='attempt.status', read_only=True, default=None)

    class Meta:
        model = AssessmentInvitation
        fields = [
            'id',
            'organization',
            'application',
            'candidate_name',
            'candidate_email',
            'stage',
            'stage_name',
            'stage_order',
            'exam',
            'exam_title',
            'exam_session',
            'attempt',
            'attempt_status',
            'token',
            'expires_at',
            'max_uses',
            'used_count',
            'status',
            'status_label',
            'sent_at',
            'opened_at',
            'started_at',
            'completed_at',
            'revoked_at',
            'notes',
            'created_at',
        ]
        read_only_fields = fields


class AssessmentInvitationCreateInputSerializer(serializers.Serializer):
    stage_id = serializers.IntegerField(min_value=1)
    application_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    application_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        required=False,
    )
    exam_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    exam_session_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    expires_at = serializers.DateTimeField(required=False, allow_null=True)
    expires_in_hours = serializers.IntegerField(min_value=1, max_value=720, required=False, default=72)
    max_uses = serializers.IntegerField(min_value=1, max_value=10, required=False, default=1)
    notes = serializers.CharField(required=False, allow_blank=True, default='')
    send_email = serializers.BooleanField(required=False, default=False)

    def validate(self, attrs):
        if not attrs.get('application_id') and not attrs.get('application_ids'):
            raise serializers.ValidationError('Sertakan application_id atau application_ids.')
        return attrs


class InvitationRevokeInputSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=300, required=False, allow_blank=True, default='')


class InvitationResendInputSerializer(serializers.Serializer):
    expires_in_hours = serializers.IntegerField(min_value=1, max_value=720, required=False, allow_null=True)
    send_email = serializers.BooleanField(required=False, default=True)


class PublicInvitationDetailSerializer(serializers.Serializer):
    token = serializers.CharField()
    status = serializers.CharField()
    status_label = serializers.CharField()
    organization_name = serializers.CharField()
    requisition_code = serializers.CharField()
    requisition_title = serializers.CharField()
    stage_name = serializers.CharField()
    stage_instructions = serializers.CharField()
    exam_id = serializers.IntegerField()
    exam_title = serializers.CharField()
    exam_duration = serializers.IntegerField()
    assessment_status_label = serializers.CharField()
    effective_disclaimer = serializers.CharField()
    candidate_name = serializers.CharField()
    expires_at = serializers.DateTimeField()
    is_expired = serializers.BooleanField()
    requires_login = serializers.BooleanField()
    attempt_id = serializers.IntegerField(allow_null=True)


class PublicInvitationStartResponseSerializer(serializers.Serializer):
    attempt = AttemptSerializer()
    invitation_status = serializers.CharField()
    created = serializers.BooleanField()
    access = serializers.CharField(required=False, allow_null=True)
    refresh = serializers.CharField(required=False, allow_null=True)
    user = UserProfileResponseSerializer(required=False, allow_null=True)


PaginatedAssessmentInvitationSerializer = paginated_serializer_class(
    AssessmentInvitationSerializer,
    'PaginatedAssessmentInvitationList',
)


def _get_org_or_404(request, org_id: int) -> Organization:
    qs = Organization.objects.all()
    if not is_admin_user(request.user):
        qs = qs.filter(is_active=True)
    return get_object_or_404(qs, pk=org_id)


class OrgRequisitionInvitationListCreateAPIView(APIView):
    permission_classes = [IsOrgHRStaff]

    @extend_schema(
        operation_id='org_requisition_invitations_list',
        parameters=[
            *PAGINATION_OPENAPI_PARAMETERS,
            OpenApiParameter(name='status', type=str, required=False),
            OpenApiParameter(name='stage_id', type=int, required=False),
            OpenApiParameter(name='search', type=str, required=False),
        ],
        responses={200: PaginatedAssessmentInvitationSerializer},
    )
    def get(self, request, org_id: int, req_id: int):
        org = _get_org_or_404(request, org_id)
        requisition = get_object_or_404(JobRequisition, pk=req_id, organization=org)
        qs = (
            AssessmentInvitation.objects
            .filter(organization=org, stage__requisition=requisition)
            .select_related('application', 'stage', 'exam', 'attempt')
        )

        inv_status = (request.query_params.get('status') or '').strip().upper()
        if inv_status:
            qs = qs.filter(status=inv_status)

        stage_id = (request.query_params.get('stage_id') or '').strip()
        if stage_id.isdigit():
            qs = qs.filter(stage_id=int(stage_id))

        search = (request.query_params.get('search') or '').strip()
        if search:
            qs = qs.filter(
                Q(application__full_name__icontains=search)
                | Q(application__email__icontains=search)
                | Q(stage__name__icontains=search)
            )

        return paginate_response(
            request,
            qs.order_by('-created_at', '-id'),
            AssessmentInvitationSerializer,
            view=self,
        )

    @extend_schema(
        operation_id='org_requisition_invitations_create',
        request=AssessmentInvitationCreateInputSerializer,
        responses={201: AssessmentInvitationSerializer(many=True)},
    )
    def post(self, request, org_id: int, req_id: int):
        org = _get_org_or_404(request, org_id)
        requisition = get_object_or_404(JobRequisition, pk=req_id, organization=org)
        serializer = AssessmentInvitationCreateInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        stage = get_object_or_404(RecruitmentStage, pk=data['stage_id'], requisition=requisition)

        app_ids = list(data.get('application_ids') or [])
        if data.get('application_id') and data['application_id'] not in app_ids:
            app_ids.append(data['application_id'])

        applications = list(
            CandidateApplication.objects.filter(
                organization=org,
                requisition=requisition,
                id__in=app_ids,
            )
        )
        if len(applications) != len(set(app_ids)):
            return Response(
                {'detail': 'Sebagian kandidat tidak ditemukan pada lowongan ini.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        exam = None
        if data.get('exam_id'):
            exam = Exam.objects.filter(pk=data['exam_id']).first()
            if exam is None:
                return Response({'detail': 'Exam tidak ditemukan.'}, status=status.HTTP_400_BAD_REQUEST)

        exam_session = None
        if data.get('exam_session_id'):
            exam_session = ExamSession.objects.filter(
                pk=data['exam_session_id'],
                organization=org,
            ).first()
            if exam_session is None:
                return Response(
                    {'detail': 'Sesi ujian tidak ditemukan pada organisasi ini.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        try:
            invitations = create_invitations(
                stage=stage,
                applications=applications,
                exam=exam,
                exam_session=exam_session,
                expires_at=data.get('expires_at'),
                expires_in_hours=data.get('expires_in_hours', 72),
                max_uses=data.get('max_uses', 1),
                notes=data.get('notes', ''),
                send_email=data.get('send_email', False),
                actor=request.user,
                request=request,
            )
        except CorporateError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            AssessmentInvitationSerializer(invitations, many=True).data,
            status=status.HTTP_201_CREATED,
        )


class OrgInvitationRevokeAPIView(APIView):
    permission_classes = [IsOrgHRStaff]

    @extend_schema(
        operation_id='org_invitations_revoke',
        request=InvitationRevokeInputSerializer,
        responses={200: AssessmentInvitationSerializer},
    )
    def post(self, request, org_id: int, inv_id: int):
        org = _get_org_or_404(request, org_id)
        invitation = get_object_or_404(
            AssessmentInvitation.objects.select_related('application', 'stage', 'exam', 'attempt'),
            pk=inv_id,
            organization=org,
        )
        serializer = InvitationRevokeInputSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        try:
            updated = revoke_invitation(
                invitation,
                reason=serializer.validated_data.get('reason', ''),
                actor=request.user,
                request=request,
            )
        except InvitationStateError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        return Response(AssessmentInvitationSerializer(updated).data)


class OrgInvitationResendAPIView(APIView):
    permission_classes = [IsOrgHRStaff]

    @extend_schema(
        operation_id='org_invitations_resend',
        request=InvitationResendInputSerializer,
        responses={200: AssessmentInvitationSerializer},
    )
    def post(self, request, org_id: int, inv_id: int):
        org = _get_org_or_404(request, org_id)
        invitation = get_object_or_404(
            AssessmentInvitation.objects.select_related('application', 'stage', 'exam', 'attempt'),
            pk=inv_id,
            organization=org,
        )
        serializer = InvitationResendInputSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        try:
            updated = resend_invitation(
                invitation,
                expires_in_hours=serializer.validated_data.get('expires_in_hours'),
                send_email=serializer.validated_data.get('send_email', True),
            )
        except InvitationStateError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        return Response(AssessmentInvitationSerializer(updated).data)


class PublicInvitationDetailAPIView(APIView):
    permission_classes = [AllowAny]
    throttle_classes = [LoginRateThrottle]

    @extend_schema(
        operation_id='public_invitation_detail',
        responses={200: PublicInvitationDetailSerializer},
    )
    def get(self, request, token: str):
        try:
            inv, requires_login = inspect_public_invitation(token)
        except InvitationStateError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_404_NOT_FOUND)

        is_matching_logged_in = bool(
            request.user
            and request.user.is_authenticated
            and inv.application.user_id
            and request.user.pk == inv.application.user_id
        )
        payload = {
            'token': inv.token,
            'status': inv.status,
            'status_label': inv.get_status_display(),
            'organization_name': inv.organization.name,
            'requisition_code': inv.application.requisition.code,
            'requisition_title': inv.application.requisition.title,
            'stage_name': inv.stage.name,
            'stage_instructions': inv.stage.instructions,
            'exam_id': inv.exam_id,
            'exam_title': inv.exam.title,
            'exam_duration': inv.exam.duration,
            'assessment_status_label': inv.exam.get_assessment_status_display(),
            'effective_disclaimer': inv.exam.get_effective_disclaimer(),
            'candidate_name': inv.application.full_name,
            'expires_at': inv.expires_at,
            'is_expired': inv.is_expired(),
            'requires_login': requires_login and not is_matching_logged_in,
            'attempt_id': inv.attempt_id,
        }
        return Response(PublicInvitationDetailSerializer(payload).data)


class PublicInvitationStartAPIView(APIView):
    permission_classes = [AllowAny]
    throttle_classes = [LoginRateThrottle]

    @extend_schema(
        operation_id='public_invitation_start',
        request=None,
        responses={200: PublicInvitationStartResponseSerializer},
    )
    def post(self, request, token: str):
        try:
            result = start_invitation_attempt(
                token,
                request_user=request.user,
                request=request,
            )
        except InvitationAuthRequiredError as exc:
            return Response(
                {'detail': str(exc), 'requires_login': True},
                status=status.HTTP_401_UNAUTHORIZED,
            )
        except InvitationStateError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        inv = sync_invitation_status(result['invitation'])
        attempt = result['attempt']
        tokens = result['tokens']
        payload = {
            'attempt': AttemptSerializer(attempt).data,
            'invitation_status': inv.status,
            'created': result['created'],
        }
        if tokens is not None:
            payload['access'] = tokens['access']
            payload['refresh'] = tokens['refresh']
            payload['user'] = UserProfileResponseSerializer.from_user(inv.application.user)
        return Response(payload, status=status.HTTP_200_OK)
