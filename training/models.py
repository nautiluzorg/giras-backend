import re
import secrets
from decimal import Decimal

from django.conf import settings as django_settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from organizations.models import ClassGroup, Organization, OrganizationBranch

INTERNAL_CERTIFICATE_DEFAULT_DISCLAIMER = (
    'Dokumen ini merupakan sertifikat penyelesaian internal yang diterbitkan oleh lembaga '
    'penyelenggara pelatihan melalui platform GIRAS. Sertifikat ini BUKAN sertifikasi profesi '
    'resmi, ijazah formal, maupun pengakuan/lisensi resmi dari instansi pemerintah atau '
    'lembaga sertifikasi internasional.'
)


def _generate_certificate_code(org_code: str = '') -> str:
    clean_org = re.sub(r'[^A-Z0-9]+', '', (org_code or '').upper())[:8] or 'ORG'
    return f'CERT-{clean_org}-{secrets.token_hex(4).upper()}'


class TrainingProgram(models.Model):
    """Training / course program managed by an organization (Task 3.4)."""

    class Status(models.TextChoices):
        DRAFT = 'DRAFT', 'Draft'
        ACTIVE = 'ACTIVE', 'Aktif'
        COMPLETED = 'COMPLETED', 'Selesai'
        ARCHIVED = 'ARCHIVED', 'Diarsipkan'

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name='training_programs',
    )
    branch = models.ForeignKey(
        OrganizationBranch,
        on_delete=models.SET_NULL,
        related_name='training_programs',
        null=True,
        blank=True,
    )
    code = models.CharField(max_length=50)
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True, default='')
    category_label = models.CharField(
        max_length=100,
        blank=True,
        default='',
        help_text='Bidang/kategori kursus configurable (mis. Bahasa, IT, Akuntansi, K3).',
    )
    level_label = models.CharField(
        max_length=80,
        blank=True,
        default='',
        help_text='Level atau angkatan program (mis. Pemula, Menengah, Batch 1).',
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.DRAFT,
    )
    pre_test_exam = models.ForeignKey(
        'exams.Exam',
        on_delete=models.SET_NULL,
        related_name='training_pre_test_programs',
        null=True,
        blank=True,
    )
    post_test_exam = models.ForeignKey(
        'exams.Exam',
        on_delete=models.SET_NULL,
        related_name='training_post_test_programs',
        null=True,
        blank=True,
    )
    passing_percentage = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal('70.00'),
        help_text='Ambang persentase ketuntasan post-test / evaluasi akhir (0–100).',
    )
    starts_at = models.DateTimeField(null=True, blank=True)
    ends_at = models.DateTimeField(null=True, blank=True)
    target_competencies = models.ManyToManyField(
        'questions.Competency',
        related_name='training_programs',
        blank=True,
    )
    created_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name='created_training_programs',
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
                name='uniq_training_program_org_code',
            ),
        ]
        indexes = [
            models.Index(
                fields=['organization', 'status'],
                name='idx_training_prog_org_status',
            ),
        ]

    def clean(self):
        if self.branch_id and self.branch.organization_id != self.organization_id:
            raise ValidationError({'branch': 'Cabang program harus berasal dari organisasi ini.'})
        if self.starts_at and self.ends_at and self.ends_at <= self.starts_at:
            raise ValidationError(
                {'ends_at': 'Tanggal selesai program harus lebih lambat dari tanggal mulai.'}
            )
        if self.passing_percentage is None or not (
            Decimal('0') <= self.passing_percentage <= Decimal('100')
        ):
            raise ValidationError(
                {'passing_percentage': 'Ambang ketuntasan harus berada di antara 0 dan 100.'}
            )
        if self.pre_test_exam_id and self.pre_test_exam.organization_id not in {
            None,
            self.organization_id,
        }:
            raise ValidationError(
                {'pre_test_exam': 'Exam pre-test harus milik organisasi ini atau ujian publik.'}
            )
        if self.post_test_exam_id and self.post_test_exam.organization_id not in {
            None,
            self.organization_id,
        }:
            raise ValidationError(
                {'post_test_exam': 'Exam post-test harus milik organisasi ini atau ujian publik.'}
            )
        if (
            self.pre_test_exam_id
            and self.post_test_exam_id
            and self.pre_test_exam_id == self.post_test_exam_id
        ):
            raise ValidationError(
                {'post_test_exam': 'Exam post-test harus berbeda dengan exam pre-test.'}
            )

    def save(self, *args, **kwargs):
        if self.code:
            self.code = self.code.strip().upper()
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.organization.code}:{self.code} - {self.title}'


class TrainingModule(models.Model):
    """Module/unit inside a TrainingProgram with optional CBT quiz or non-CBT practical eval."""

    class ModuleType(models.TextChoices):
        LESSON = 'LESSON', 'Materi / Pembelajaran'
        QUIZ = 'QUIZ', 'Ujian / Kuis Modul (CBT)'
        PRACTICAL_EVAL = 'PRACTICAL_EVAL', 'Evaluasi Praktik (Non-CBT)'
        FINAL_EVAL = 'FINAL_EVAL', 'Evaluasi Akhir Modul'

    program = models.ForeignKey(
        TrainingProgram,
        on_delete=models.CASCADE,
        related_name='modules',
    )
    module_order = models.PositiveIntegerField(default=1)
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True, default='')
    module_type = models.CharField(
        max_length=30,
        choices=ModuleType.choices,
        default=ModuleType.QUIZ,
    )
    exam = models.ForeignKey(
        'exams.Exam',
        on_delete=models.SET_NULL,
        related_name='training_modules',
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
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['program_id', 'module_order', 'id']
        constraints = [
            models.UniqueConstraint(
                fields=['program', 'module_order'],
                name='uniq_training_module_prog_order',
            ),
        ]

    def clean(self):
        if self.exam_id and self.program_id:
            if self.exam.organization_id not in {None, self.program.organization_id}:
                raise ValidationError(
                    {'exam': 'Exam modul harus milik organisasi ini atau ujian publik.'}
                )
        if self.min_passing_percentage is not None and not (
            Decimal('0') <= self.min_passing_percentage <= Decimal('100')
        ):
            raise ValidationError(
                {'min_passing_percentage': 'Ambang ketuntasan modul harus antara 0 dan 100.'}
            )

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.program.code} Modul {self.module_order}: {self.title}'


class TrainingEnrollment(models.Model):
    """Participant enrollment in a TrainingProgram."""

    class Status(models.TextChoices):
        ENROLLED = 'ENROLLED', 'Terdaftar'
        IN_PROGRESS = 'IN_PROGRESS', 'Sedang Berjalan'
        COMPLETED = 'COMPLETED', 'Selesai'
        DROPPED = 'DROPPED', 'Mengundurkan Diri / Gugur'

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name='training_enrollments',
    )
    program = models.ForeignKey(
        TrainingProgram,
        on_delete=models.CASCADE,
        related_name='enrollments',
    )
    user = models.ForeignKey(
        django_settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='training_enrollments',
    )
    class_group = models.ForeignKey(
        ClassGroup,
        on_delete=models.SET_NULL,
        related_name='training_enrollments',
        null=True,
        blank=True,
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.ENROLLED,
    )
    participant_level = models.CharField(
        max_length=80,
        blank=True,
        default='',
        help_text='Level penempatan/kompetensi peserta pada program.',
    )
    pre_test_attempt = models.ForeignKey(
        'attempts.Attempt',
        on_delete=models.SET_NULL,
        related_name='training_pre_test_enrollments',
        null=True,
        blank=True,
    )
    post_test_attempt = models.ForeignKey(
        'attempts.Attempt',
        on_delete=models.SET_NULL,
        related_name='training_post_test_enrollments',
        null=True,
        blank=True,
    )
    notes = models.TextField(blank=True, default='')
    enrolled_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name='created_training_enrollments',
        null=True,
        blank=True,
    )
    enrolled_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-enrolled_at', '-id']
        constraints = [
            models.UniqueConstraint(
                fields=['program', 'user'],
                name='uniq_training_enrollment_prog_user',
            ),
        ]
        indexes = [
            models.Index(
                fields=['organization', 'program', 'status'],
                name='idx_training_enr_org_prog_st',
            ),
            models.Index(
                fields=['organization', 'user'],
                name='idx_training_enr_org_user',
            ),
        ]

    def clean(self):
        if self.program_id and self.organization_id:
            if self.program.organization_id != self.organization_id:
                raise ValidationError(
                    {'program': 'Program pelatihan harus berasal dari organisasi yang sama.'}
                )
        if self.class_group_id and self.organization_id:
            if self.class_group.organization_id != self.organization_id:
                raise ValidationError(
                    {'class_group': 'Kelas/batch harus berasal dari organisasi yang sama.'}
                )
        if self.pre_test_attempt_id and self.pre_test_attempt.participant_id != self.user_id:
            raise ValidationError(
                {'pre_test_attempt': 'Attempt pre-test harus milik peserta yang sama.'}
            )
        if self.post_test_attempt_id and self.post_test_attempt.participant_id != self.user_id:
            raise ValidationError(
                {'post_test_attempt': 'Attempt post-test harus milik peserta yang sama.'}
            )

    def save(self, *args, **kwargs):
        if self.program_id and not self.organization_id:
            self.organization_id = self.program.organization_id
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.program.code} | {self.user_id} ({self.status})'


class InternalCertificate(models.Model):
    """Non-official internal training completion certificate (Bagian 14 compliant, Task 3.5)."""

    class Status(models.TextChoices):
        ACTIVE = 'ACTIVE', 'Aktif / Valid'
        REVOKED = 'REVOKED', 'Dicabut'

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name='internal_certificates',
    )
    program = models.ForeignKey(
        TrainingProgram,
        on_delete=models.CASCADE,
        related_name='certificates',
    )
    enrollment = models.ForeignKey(
        TrainingEnrollment,
        on_delete=models.CASCADE,
        related_name='certificates',
    )
    user = models.ForeignKey(
        django_settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='internal_certificates',
    )
    certificate_code = models.CharField(max_length=64, unique=True)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.ACTIVE,
    )
    recipient_name = models.CharField(max_length=200)
    organization_name = models.CharField(max_length=200)
    program_code = models.CharField(max_length=50)
    program_title = models.CharField(max_length=200)
    category_label = models.CharField(max_length=100, blank=True, default='')
    level_label = models.CharField(max_length=80, blank=True, default='')
    pre_test_percentage = models.DecimalField(
        max_digits=5,
        decimal_places=1,
        null=True,
        blank=True,
    )
    post_test_percentage = models.DecimalField(
        max_digits=5,
        decimal_places=1,
        null=True,
        blank=True,
    )
    learning_gain_delta = models.DecimalField(
        max_digits=6,
        decimal_places=1,
        null=True,
        blank=True,
    )
    signatory_name = models.CharField(max_length=150, blank=True, default='')
    signatory_title = models.CharField(max_length=150, blank=True, default='')
    disclaimer_text = models.TextField(
        blank=True,
        default=INTERNAL_CERTIFICATE_DEFAULT_DISCLAIMER,
    )
    issued_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name='issued_internal_certificates',
        null=True,
        blank=True,
    )
    issued_at = models.DateTimeField(default=timezone.now)
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoked_reason = models.TextField(blank=True, default='')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-issued_at', '-id']
        indexes = [
            models.Index(
                fields=['organization', 'program', 'status'],
                name='idx_training_cert_org_prog_st',
            ),
            models.Index(
                fields=['organization', 'user'],
                name='idx_training_cert_org_user',
            ),
        ]

    def get_effective_disclaimer(self) -> str:
        text = (self.disclaimer_text or '').strip()
        return text or INTERNAL_CERTIFICATE_DEFAULT_DISCLAIMER

    def clean(self):
        if self.enrollment_id:
            if self.program_id and self.enrollment.program_id != self.program_id:
                raise ValidationError(
                    {'enrollment': 'Enrollment harus berasal dari program pelatihan yang sama.'}
                )
            if self.organization_id and self.enrollment.organization_id != self.organization_id:
                raise ValidationError(
                    {'organization': 'Organisasi sertifikat harus sama dengan organisasi enrollment.'}
                )
            if self.user_id and self.enrollment.user_id != self.user_id:
                raise ValidationError(
                    {'user': 'Penerima sertifikat harus sama dengan peserta enrollment.'}
                )

    def save(self, *args, **kwargs):
        if not self.certificate_code:
            org_code = self.organization.code if self.organization_id else ''
            candidate = _generate_certificate_code(org_code)
            while InternalCertificate.objects.filter(certificate_code=candidate).exists():
                candidate = _generate_certificate_code(org_code)
            self.certificate_code = candidate
        else:
            self.certificate_code = self.certificate_code.strip().upper()
        if not (self.disclaimer_text or '').strip():
            self.disclaimer_text = INTERNAL_CERTIFICATE_DEFAULT_DISCLAIMER
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.certificate_code} ({self.recipient_name} - {self.status})'
