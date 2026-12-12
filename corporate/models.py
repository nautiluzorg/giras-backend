import secrets
from decimal import Decimal

from django.conf import settings as django_settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from organizations.models import Organization, OrganizationBranch


class JobRequisition(models.Model):
    class EmploymentType(models.TextChoices):
        FULL_TIME = 'FULL_TIME', 'Full-Time / Tetap'
        CONTRACT = 'CONTRACT', 'Kontrak (PKWT)'
        INTERNSHIP = 'INTERNSHIP', 'Magang / Internship'
        MANAGEMENT_TRAINEE = 'MANAGEMENT_TRAINEE', 'Management Trainee'
        INTERNAL_PROMOTION = 'INTERNAL_PROMOTION', 'Promosi / Seleksi Internal'

    class Status(models.TextChoices):
        DRAFT = 'DRAFT', 'Draft'
        OPEN = 'OPEN', 'Dibuka'
        CLOSED = 'CLOSED', 'Ditutup'
        ARCHIVED = 'ARCHIVED', 'Diarsipkan'

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name='job_requisitions',
    )
    branch = models.ForeignKey(
        OrganizationBranch,
        on_delete=models.SET_NULL,
        related_name='job_requisitions',
        null=True,
        blank=True,
    )
    code = models.CharField(max_length=50)
    title = models.CharField(max_length=200)
    department = models.CharField(max_length=120, blank=True, default='')
    description = models.TextField(blank=True, default='')
    employment_type = models.CharField(
        max_length=30,
        choices=EmploymentType.choices,
        default=EmploymentType.FULL_TIME,
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.DRAFT,
    )
    target_headcount = models.PositiveIntegerField(default=1)
    opens_at = models.DateTimeField(null=True, blank=True)
    closes_at = models.DateTimeField(null=True, blank=True)
    target_competencies = models.ManyToManyField(
        'questions.Competency',
        related_name='job_requisitions',
        blank=True,
    )
    created_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name='created_job_requisitions',
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at', '-id']
        constraints = [
            models.UniqueConstraint(
                fields=['organization', 'code'],
                name='uniq_corp_requisition_org_code',
            ),
        ]
        indexes = [
            models.Index(
                fields=['organization', 'status'],
                name='idx_corp_req_org_status',
            ),
        ]

    def clean(self):
        if self.branch_id and self.branch.organization_id != self.organization_id:
            raise ValidationError({'branch': 'Cabang lowongan harus berasal dari organisasi ini.'})
        if self.opens_at and self.closes_at and self.closes_at <= self.opens_at:
            raise ValidationError(
                {'closes_at': 'Tanggal tutup lowongan harus lebih lambat dari tanggal buka.'}
            )

    def save(self, *args, **kwargs):
        if self.code:
            self.code = self.code.strip().upper()
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.organization.code}:{self.code} - {self.title}'


class RecruitmentStage(models.Model):
    class StageType(models.TextChoices):
        CBT_EXAM = 'CBT_EXAM', 'Tes CBT / Online Assessment'
        TECHNICAL_CASE = 'TECHNICAL_CASE', 'Tes Teknis / Studi Kasus'
        INTERVIEW = 'INTERVIEW', 'Wawancara (Non-CBT)'
        PRACTICAL = 'PRACTICAL', 'Uji Praktik / Lapangan (Non-CBT)'
        PORTFOLIO = 'PORTFOLIO', 'Review Portofolio / Administrasi'

    requisition = models.ForeignKey(
        JobRequisition,
        on_delete=models.CASCADE,
        related_name='stages',
    )
    stage_order = models.PositiveIntegerField(default=1)
    name = models.CharField(max_length=150)
    stage_type = models.CharField(
        max_length=30,
        choices=StageType.choices,
        default=StageType.CBT_EXAM,
    )
    exam = models.ForeignKey(
        'exams.Exam',
        on_delete=models.SET_NULL,
        related_name='recruitment_stages',
        null=True,
        blank=True,
    )
    min_passing_percentage = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
    )
    is_required = models.BooleanField(default=True)
    instructions = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['requisition_id', 'stage_order', 'id']
        constraints = [
            models.UniqueConstraint(
                fields=['requisition', 'stage_order'],
                name='uniq_corp_stage_req_order',
            ),
        ]

    def clean(self):
        if self.exam_id and self.requisition_id:
            exam_org_id = self.exam.organization_id
            if exam_org_id is not None and exam_org_id != self.requisition.organization_id:
                raise ValidationError(
                    {'exam': 'Ujian tahapan seleksi harus milik organisasi ini atau ujian publik.'}
                )

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.requisition.code} Stage {self.stage_order}: {self.name}'


class CandidateApplication(models.Model):
    class Status(models.TextChoices):
        APPLIED = 'APPLIED', 'Melamar / Terdaftar'
        INVITED = 'INVITED', 'Diundang Tes'
        IN_PROGRESS = 'IN_PROGRESS', 'Dalam Proses Seleksi'
        SHORTLISTED = 'SHORTLISTED', 'Shortlisted'
        OFFERED = 'OFFERED', 'Penawaran (Offered)'
        HIRED = 'HIRED', 'Diterima (Hired)'
        REJECTED = 'REJECTED', 'Tidak Lolos'
        WITHDRAWN = 'WITHDRAWN', 'Mengundurkan Diri'

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name='candidate_applications',
    )
    requisition = models.ForeignKey(
        JobRequisition,
        on_delete=models.CASCADE,
        related_name='applications',
    )
    user = models.ForeignKey(
        django_settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name='candidate_applications',
        null=True,
        blank=True,
    )
    candidate_code = models.CharField(max_length=64, blank=True, default='')
    full_name = models.CharField(max_length=150)
    email = models.EmailField()
    phone_number = models.CharField(max_length=40, blank=True, default='')
    source = models.CharField(
        max_length=80,
        blank=True,
        default='',
        help_text='Sumber kandidat (mis. Job Portal, Referral, Internal, Campus Hiring).',
    )
    current_stage = models.ForeignKey(
        RecruitmentStage,
        on_delete=models.SET_NULL,
        related_name='current_candidates',
        null=True,
        blank=True,
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.APPLIED,
    )
    hr_notes = models.TextField(blank=True, default='')
    applied_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-applied_at', '-id']
        constraints = [
            models.UniqueConstraint(
                fields=['requisition', 'email'],
                name='uniq_corp_candidate_req_email',
            ),
        ]
        indexes = [
            models.Index(
                fields=['organization', 'requisition', 'status'],
                name='idx_corp_cand_org_req_status',
            ),
            models.Index(
                fields=['organization', 'email'],
                name='idx_corp_cand_org_email',
            ),
        ]

    def clean(self):
        if self.requisition_id and self.organization_id:
            if self.requisition.organization_id != self.organization_id:
                raise ValidationError(
                    {'requisition': 'Lowongan harus berasal dari organisasi yang sama.'}
                )
        if self.current_stage_id and self.requisition_id:
            if self.current_stage.requisition_id != self.requisition_id:
                raise ValidationError(
                    {'current_stage': 'Tahapan saat ini harus milik lowongan yang sama.'}
                )

    def save(self, *args, **kwargs):
        if self.email:
            self.email = self.email.strip().lower()
        if self.requisition_id and not self.organization_id:
            self.organization_id = self.requisition.organization_id
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.requisition.code} | {self.full_name} ({self.status})'


def _generate_invitation_token() -> str:
    return secrets.token_urlsafe(32)[:64]


class AssessmentInvitation(models.Model):
    class Status(models.TextChoices):
        PENDING = 'PENDING', 'Menunggu Dibuka'
        OPENED = 'OPENED', 'Sudah Dibuka'
        STARTED = 'STARTED', 'Sedang Dikerjakan'
        COMPLETED = 'COMPLETED', 'Selesai'
        EXPIRED = 'EXPIRED', 'Kedaluwarsa'
        REVOKED = 'REVOKED', 'Dibatalkan'

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name='assessment_invitations',
    )
    application = models.ForeignKey(
        CandidateApplication,
        on_delete=models.CASCADE,
        related_name='invitations',
    )
    stage = models.ForeignKey(
        RecruitmentStage,
        on_delete=models.CASCADE,
        related_name='invitations',
    )
    exam = models.ForeignKey(
        'exams.Exam',
        on_delete=models.PROTECT,
        related_name='corporate_invitations',
    )
    exam_session = models.ForeignKey(
        'exams.ExamSession',
        on_delete=models.SET_NULL,
        related_name='corporate_invitations',
        null=True,
        blank=True,
    )
    attempt = models.ForeignKey(
        'attempts.Attempt',
        on_delete=models.SET_NULL,
        related_name='corporate_invitations',
        null=True,
        blank=True,
    )
    token = models.CharField(
        max_length=64,
        unique=True,
        default=_generate_invitation_token,
    )
    expires_at = models.DateTimeField()
    max_uses = models.PositiveIntegerField(default=1)
    used_count = models.PositiveIntegerField(default=0)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
    )
    sent_at = models.DateTimeField(null=True, blank=True)
    opened_at = models.DateTimeField(null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    notes = models.TextField(blank=True, default='')
    created_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name='created_assessment_invitations',
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at', '-id']
        indexes = [
            models.Index(
                fields=['organization', 'status'],
                name='idx_corp_inv_org_status',
            ),
            models.Index(
                fields=['application', 'stage'],
                name='idx_corp_inv_app_stage',
            ),
        ]

    def is_expired(self, now=None) -> bool:
        now = now or timezone.now()
        return bool(self.expires_at and now > self.expires_at)

    def clean(self):
        if self.application_id and self.organization_id:
            if self.application.organization_id != self.organization_id:
                raise ValidationError(
                    {'application': 'Kandidat harus berasal dari organisasi yang sama.'}
                )
        if self.stage_id and self.application_id:
            if self.stage.requisition_id != self.application.requisition_id:
                raise ValidationError(
                    {'stage': 'Tahapan undangan harus milik lowongan yang sama dengan kandidat.'}
                )

    def save(self, *args, **kwargs):
        if not self.token:
            self.token = _generate_invitation_token()
        if self.application_id and not self.organization_id:
            self.organization_id = self.application.organization_id
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f'Invite({self.application.email} -> {self.exam_id}, {self.status})'


class RequisitionCompetencyTarget(models.Model):
    """Weighted competency framework target for a JobRequisition (Task 3.3)."""

    requisition = models.ForeignKey(
        JobRequisition,
        on_delete=models.CASCADE,
        related_name='competency_targets',
    )
    competency = models.ForeignKey(
        'questions.Competency',
        on_delete=models.PROTECT,
        related_name='requisition_targets',
    )
    target_percentage = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal('70.00'),
        help_text='Ambang target capaian kompetensi dalam persen (0–100).',
    )
    weight = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        default=Decimal('1.00'),
        help_text='Bobot relatif kompetensi pada perhitungan Competency Fit Score (> 0).',
    )
    is_mandatory = models.BooleanField(
        default=True,
        help_text='Menandai kompetensi utama/kritis untuk posisi ini.',
    )
    notes = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-weight', 'competency__name', 'id']
        constraints = [
            models.UniqueConstraint(
                fields=['requisition', 'competency'],
                name='uniq_corp_comp_target_req_comp',
            ),
        ]
        indexes = [
            models.Index(
                fields=['requisition', 'is_mandatory'],
                name='idx_corp_comp_req_mand',
            ),
        ]

    def clean(self):
        if self.target_percentage is None or not (
            Decimal('0') <= self.target_percentage <= Decimal('100')
        ):
            raise ValidationError(
                {'target_percentage': 'Target persentase kompetensi harus berada di antara 0 dan 100.'}
            )
        if self.weight is None or self.weight <= Decimal('0'):
            raise ValidationError({'weight': 'Bobot kompetensi harus lebih besar dari 0.'})

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return (
            f'{self.requisition.code} | {self.competency.code} '
            f'(target {self.target_percentage}%, w={self.weight})'
        )
