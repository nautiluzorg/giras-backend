from django.conf import settings as django_settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils.text import slugify


class Organization(models.Model):
    class OrgType(models.TextChoices):
        SCHOOL = 'SCHOOL', 'Sekolah (SD/SMP/SMA/SMK)'
        BIMBEL = 'BIMBEL', 'Bimbingan Belajar / Tutoring'
        COURSE = 'COURSE', 'Lembaga Kursus & Pelatihan'
        CORPORATE = 'CORPORATE', 'Perusahaan / Korporasi'
        OTHER = 'OTHER', 'Institusi Lainnya'

    code = models.CharField(max_length=50, unique=True)
    slug = models.SlugField(max_length=120, unique=True)
    name = models.CharField(max_length=200)
    org_type = models.CharField(
        max_length=20,
        choices=OrgType.choices,
        default=OrgType.SCHOOL,
    )
    education_levels = models.ManyToManyField(
        'questions.EducationLevel',
        related_name='organizations',
        blank=True,
    )
    email = models.EmailField(blank=True, default='')
    phone = models.CharField(max_length=40, blank=True, default='')
    city = models.CharField(max_length=100, blank=True, default='')
    province = models.CharField(max_length=100, blank=True, default='')
    address = models.TextField(blank=True, default='')
    is_active = models.BooleanField(default=True)
    settings = models.JSONField(default=dict, blank=True)
    created_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name='created_organizations',
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name', 'id']
        indexes = [
            models.Index(fields=['org_type', 'is_active'], name='idx_org_type_active'),
        ]

    def save(self, *args, **kwargs):
        if self.code:
            self.code = self.code.strip().upper()
        if not self.slug and (self.name or self.code):
            self.slug = slugify(self.name or self.code)[:120]
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.code} - {self.name}'


class OrganizationBranch(models.Model):
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name='branches',
    )
    code = models.CharField(max_length=50)
    name = models.CharField(max_length=200)
    city = models.CharField(max_length=100, blank=True, default='')
    address = models.TextField(blank=True, default='')
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['organization_id', 'name', 'id']
        constraints = [
            models.UniqueConstraint(
                fields=['organization', 'code'],
                name='uniq_org_branch_code',
            ),
        ]
        indexes = [
            models.Index(fields=['organization', 'is_active'], name='idx_org_branch_active'),
        ]

    def save(self, *args, **kwargs):
        if self.code:
            self.code = self.code.strip().upper()
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.organization.code}:{self.code} - {self.name}'


class OrganizationMember(models.Model):
    class Role(models.TextChoices):
        ORG_ADMIN = 'ORG_ADMIN', 'Admin Institusi'
        PRINCIPAL = 'PRINCIPAL', 'Kepala Sekolah / Pimpinan'
        TEACHER = 'TEACHER', 'Guru / Tutor'
        PROCTOR = 'PROCTOR', 'Pengawas Ujian'
        HR_RECRUITER = 'HR_RECRUITER', 'HR / Recruiter'
        TRAINER = 'TRAINER', 'Instruktur / Trainer'
        STUDENT = 'STUDENT', 'Siswa / Peserta'

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name='members',
    )
    user = models.ForeignKey(
        django_settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='organization_memberships',
    )
    role = models.CharField(
        max_length=20,
        choices=Role.choices,
        default=Role.STUDENT,
    )
    branch = models.ForeignKey(
        OrganizationBranch,
        on_delete=models.SET_NULL,
        related_name='members',
        null=True,
        blank=True,
    )
    member_code = models.CharField(
        max_length=64,
        blank=True,
        default='',
        help_text='NIS, NIP, atau nomor induk anggota di institusi.',
    )
    is_active = models.BooleanField(default=True)
    joined_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['organization_id', 'role', 'id']
        constraints = [
            models.UniqueConstraint(
                fields=['organization', 'user'],
                name='uniq_org_member_user',
            ),
        ]
        indexes = [
            models.Index(fields=['organization', 'role', 'is_active'], name='idx_org_member_role'),
            models.Index(fields=['user', 'is_active'], name='idx_org_member_user_active'),
        ]

    def clean(self):
        if self.branch_id and self.branch.organization_id != self.organization_id:
            raise ValidationError(
                {'branch': 'Cabang harus berasal dari organisasi yang sama.'}
            )

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.organization.code} | {self.user.username} ({self.role})'


class ClassGroup(models.Model):
    class GroupType(models.TextChoices):
        CLASS = 'CLASS', 'Kelas'
        BATCH = 'BATCH', 'Batch / Angkatan'
        COHORT = 'COHORT', 'Kelompok Belajar / Cohort'
        DEPARTMENT = 'DEPARTMENT', 'Departemen / Divisi'

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name='class_groups',
    )
    branch = models.ForeignKey(
        OrganizationBranch,
        on_delete=models.SET_NULL,
        related_name='class_groups',
        null=True,
        blank=True,
    )
    code = models.CharField(max_length=50)
    name = models.CharField(max_length=200)
    academic_year = models.CharField(
        max_length=32,
        blank=True,
        default='',
        help_text='Tahun ajaran atau periode batch (mis. 2026/2027).',
    )
    group_type = models.CharField(
        max_length=20,
        choices=GroupType.choices,
        default=GroupType.CLASS,
    )
    education_level = models.ForeignKey(
        'questions.EducationLevel',
        on_delete=models.SET_NULL,
        related_name='class_groups',
        null=True,
        blank=True,
    )
    homeroom_teacher = models.ForeignKey(
        django_settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name='homeroom_class_groups',
        null=True,
        blank=True,
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['organization_id', 'academic_year', 'name', 'id']
        constraints = [
            models.UniqueConstraint(
                fields=['organization', 'code'],
                name='uniq_org_class_group_code',
            ),
        ]
        indexes = [
            models.Index(fields=['organization', 'is_active'], name='idx_class_group_org_active'),
            models.Index(fields=['organization', 'academic_year'], name='idx_class_group_org_year'),
        ]

    def clean(self):
        if self.branch_id and self.branch.organization_id != self.organization_id:
            raise ValidationError(
                {'branch': 'Cabang kelas harus berasal dari organisasi yang sama.'}
            )

    def save(self, *args, **kwargs):
        if self.code:
            self.code = self.code.strip().upper()
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.organization.code}:{self.code} - {self.name}'


class ClassGroupMember(models.Model):
    class_group = models.ForeignKey(
        ClassGroup,
        on_delete=models.CASCADE,
        related_name='memberships',
    )
    member = models.ForeignKey(
        OrganizationMember,
        on_delete=models.CASCADE,
        related_name='class_memberships',
    )
    is_active = models.BooleanField(default=True)
    enrolled_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['class_group_id', 'id']
        constraints = [
            models.UniqueConstraint(
                fields=['class_group', 'member'],
                name='uniq_class_group_member',
            ),
        ]
        indexes = [
            models.Index(fields=['class_group', 'is_active'], name='idx_cg_member_active'),
        ]

    def clean(self):
        if (
            self.class_group_id
            and self.member_id
            and self.member.organization_id != self.class_group.organization_id
        ):
            raise ValidationError(
                'Anggota kelas harus berasal dari organisasi yang sama dengan kelas.'
            )

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.class_group.code} -> {self.member.user.username}'


class OrganizationAPIKey(models.Model):
    """Scoped, hashed API key for organization third-party HRIS/LMS integrations."""

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name='api_keys',
    )
    name = models.CharField(max_length=120)
    key_prefix = models.CharField(max_length=24, db_index=True)
    key_hash = models.CharField(max_length=64, unique=True)
    scopes = models.JSONField(default=list, blank=True)
    is_active = models.BooleanField(default=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name='created_org_api_keys',
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at', '-id']
        indexes = [
            models.Index(
                fields=['organization', 'is_active'],
                name='idx_org_apikey_org_active',
            ),
        ]

    def __str__(self):
        return f'{self.organization.code} APIKey {self.key_prefix}*** ({self.name})'


class OrganizationWebhookEndpoint(models.Model):
    """HTTPS-only signed outbound webhook endpoint for organization integrations."""

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name='webhook_endpoints',
    )
    name = models.CharField(max_length=120)
    target_url = models.URLField(max_length=500)
    signing_secret = models.CharField(max_length=128)
    events = models.JSONField(default=list, blank=True)
    is_active = models.BooleanField(default=True)
    last_delivered_at = models.DateTimeField(null=True, blank=True)
    last_status_code = models.PositiveSmallIntegerField(null=True, blank=True)
    created_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name='created_org_webhooks',
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at', '-id']
        indexes = [
            models.Index(
                fields=['organization', 'is_active'],
                name='idx_org_webhook_org_active',
            ),
        ]

    def __str__(self):
        return f'{self.organization.code} Webhook: {self.name}'


class WebhookDeliveryLog(models.Model):
    """Audit trail of signed outbound webhook deliveries per organization endpoint."""

    class Status(models.TextChoices):
        PENDING = 'PENDING', 'Menunggu'
        SUCCESS = 'SUCCESS', 'Berhasil'
        FAILED = 'FAILED', 'Gagal'

    endpoint = models.ForeignKey(
        OrganizationWebhookEndpoint,
        on_delete=models.CASCADE,
        related_name='deliveries',
    )
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name='webhook_deliveries',
    )
    event_type = models.CharField(max_length=60)
    payload = models.JSONField(default=dict)
    signature = models.CharField(max_length=128, blank=True, default='')
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
    )
    http_status_code = models.PositiveSmallIntegerField(null=True, blank=True)
    response_excerpt = models.TextField(blank=True, default='')
    error_message = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at', '-id']
        indexes = [
            models.Index(
                fields=['endpoint', '-created_at'],
                name='idx_webhook_delivery_ep_time',
            ),
        ]

    def __str__(self):
        return f'WebhookDelivery #{self.pk} ({self.event_type} -> {self.status})'
