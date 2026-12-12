from django.conf import settings
from django.db import models
from django.utils import timezone

from exams.models import DEFAULT_DISCLAIMERS, AssessmentStatus


class TryoutPackage(models.Model):
    code = models.CharField(max_length=50, unique=True)
    slug = models.SlugField(max_length=120, unique=True)
    title = models.CharField(max_length=200)
    subtitle = models.CharField(max_length=250, blank=True)
    description = models.TextField(blank=True)
    category = models.ForeignKey(
        'questions.AssessmentCategory',
        on_delete=models.SET_NULL,
        related_name='packages',
        null=True,
        blank=True,
    )
    market_category = models.ForeignKey(
        'questions.MarketCategory',
        on_delete=models.SET_NULL,
        related_name='packages',
        null=True,
        blank=True,
    )
    education_level = models.ForeignKey(
        'questions.EducationLevel',
        on_delete=models.SET_NULL,
        related_name='packages',
        null=True,
        blank=True,
    )
    exam_type = models.ForeignKey(
        'questions.ExamType',
        on_delete=models.SET_NULL,
        related_name='packages',
        null=True,
        blank=True,
    )
    badge = models.CharField(max_length=60, blank=True)
    highlights = models.JSONField(default=list, blank=True)
    price_idr = models.PositiveIntegerField(
        default=0,
        help_text='Harga paket dalam Rupiah (0 = gratis).',
    )
    original_price_idr = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text='Harga coret opsional untuk tampilan promo.',
    )
    duration_days = models.PositiveIntegerField(
        default=365,
        help_text='Masa aktif akses dalam hari (0 = selamanya).',
    )
    exams = models.ManyToManyField(
        'exams.Exam',
        related_name='packages',
        blank=True,
    )
    is_active = models.BooleanField(default=True)
    is_featured = models.BooleanField(default=False)
    display_order = models.PositiveIntegerField(default=0)
    assessment_status = models.CharField(
        max_length=30,
        choices=AssessmentStatus.choices,
        default=AssessmentStatus.PREPARATION_SIMULATION,
        help_text='Klasifikasi status paket sesuai aturan konten (Bagian 14).',
    )
    disclaimer_text = models.TextField(
        blank=True,
        default='',
        help_text='Catatan batasan/disclaimer khusus paket (kosongkan untuk memakai disclaimer standar).',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['display_order', '-is_featured', 'id']
        indexes = [
            models.Index(fields=['is_active', 'display_order'], name='idx_pkg_active_order'),
        ]

    @property
    def is_free(self) -> bool:
        return self.price_idr == 0

    def get_effective_disclaimer(self) -> str:
        custom = (self.disclaimer_text or '').strip()
        if custom:
            return custom
        return DEFAULT_DISCLAIMERS.get(self.assessment_status, '')

    def __str__(self):
        return f'{self.code} - {self.title}'


class Voucher(models.Model):
    class DiscountType(models.TextChoices):
        PERCENT = 'PERCENT', 'Persentase (%)'
        FIXED_IDR = 'FIXED_IDR', 'Nominal Rupiah (Rp)'
        FREE_ACCESS = 'FREE_ACCESS', 'Akses Gratis 100% (Sekolah/Bimbel)'

    code = models.CharField(max_length=50, unique=True)
    description = models.CharField(max_length=200, blank=True)
    discount_type = models.CharField(
        max_length=20,
        choices=DiscountType.choices,
        default=DiscountType.PERCENT,
    )
    discount_value = models.PositiveIntegerField(
        default=0,
        help_text='Nilai persen (1-100) atau nominal Rp. Diabaikan untuk FREE_ACCESS.',
    )
    package = models.ForeignKey(
        TryoutPackage,
        on_delete=models.SET_NULL,
        related_name='vouchers',
        null=True,
        blank=True,
        help_text='Kosongkan jika berlaku untuk semua paket.',
    )
    max_uses = models.PositiveIntegerField(
        default=0,
        help_text='0 berarti kuota pemakaian tidak dibatasi.',
    )
    used_count = models.PositiveIntegerField(default=0)
    valid_from = models.DateTimeField(null=True, blank=True)
    valid_until = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name='created_vouchers',
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(
                fields=['is_active', '-created_at'],
                name='idx_voucher_active_created',
            ),
        ]

    def save(self, *args, **kwargs):
        if self.code:
            self.code = self.code.strip().upper()
        super().save(*args, **kwargs)

    def is_within_validity(self, now=None) -> bool:
        now = now or timezone.now()
        if self.valid_from and now < self.valid_from:
            return False
        if self.valid_until and now > self.valid_until:
            return False
        return True

    def __str__(self):
        return f'{self.code} ({self.discount_type})'


class Order(models.Model):
    class Status(models.TextChoices):
        PENDING_PAYMENT = 'PENDING_PAYMENT', 'Menunggu Pembayaran'
        PAID = 'PAID', 'Lunas / Aktif'
        EXPIRED = 'EXPIRED', 'Kedaluwarsa'
        CANCELLED = 'CANCELLED', 'Dibatalkan'
        REFUNDED = 'REFUNDED', 'Dikembalikan (Refund)'
        FAILED = 'FAILED', 'Gagal'

    class PaymentProvider(models.TextChoices):
        MANUAL = 'MANUAL', 'Transfer Manual / QRIS Statis'
        MIDTRANS = 'MIDTRANS', 'Midtrans Snap'
        FREE = 'FREE', 'Gratis / Kode Akses'

    invoice_number = models.CharField(max_length=40, unique=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='orders',
    )
    package = models.ForeignKey(
        TryoutPackage,
        on_delete=models.PROTECT,
        related_name='orders',
    )
    voucher = models.ForeignKey(
        Voucher,
        on_delete=models.SET_NULL,
        related_name='orders',
        null=True,
        blank=True,
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING_PAYMENT,
    )
    subtotal_idr = models.PositiveIntegerField(default=0)
    discount_idr = models.PositiveIntegerField(default=0)
    total_idr = models.PositiveIntegerField(default=0)
    payment_provider = models.CharField(
        max_length=20,
        choices=PaymentProvider.choices,
        default=PaymentProvider.MANUAL,
    )
    payment_reference = models.CharField(max_length=120, blank=True)
    payment_url = models.URLField(max_length=500, blank=True)
    payment_instructions = models.JSONField(default=dict, blank=True)
    customer_note = models.TextField(blank=True)
    admin_note = models.TextField(blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name='approved_orders',
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['user', 'status'], name='idx_order_user_status'),
            models.Index(fields=['status', 'created_at'], name='idx_order_status_created'),
        ]

    def __str__(self):
        return f'{self.invoice_number} ({self.status}) - Rp{self.total_idr:,}'


class PaymentWebhookEvent(models.Model):
    provider = models.CharField(max_length=30)
    event_id = models.CharField(max_length=120, blank=True)
    order = models.ForeignKey(
        Order,
        on_delete=models.SET_NULL,
        related_name='webhook_events',
        null=True,
        blank=True,
    )
    payload = models.JSONField(default=dict)
    signature_valid = models.BooleanField(default=False)
    processed = models.BooleanField(default=False)
    received_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-received_at']

    def __str__(self):
        return f'{self.provider} webhook #{self.pk} (valid={self.signature_valid})'


class SubscriptionPlan(models.Model):
    class BillingCycle(models.TextChoices):
        MONTHLY = 'MONTHLY', 'Bulanan'
        SEMESTER = 'SEMESTER', 'Per Semester (6 Bulan)'
        ANNUAL = 'ANNUAL', 'Tahunan'
        CUSTOM = 'CUSTOM', 'Kustom / Enterprise'

    code = models.CharField(max_length=50, unique=True)
    name = models.CharField(max_length=150)
    description = models.TextField(blank=True, default='')
    billing_cycle = models.CharField(
        max_length=20,
        choices=BillingCycle.choices,
        default=BillingCycle.ANNUAL,
    )
    price_idr = models.PositiveIntegerField(default=0)
    max_active_participants = models.PositiveIntegerField(
        default=100,
        help_text='Batas maksimum siswa/peserta aktif (0 = tidak dibatasi).',
    )
    max_staff_admins = models.PositiveIntegerField(
        default=5,
        help_text='Batas maksimum staf/guru/pengawas/admin aktif (0 = tidak dibatasi).',
    )
    max_exams = models.PositiveIntegerField(
        default=0,
        help_text='Batas maksimum ujian aktif organisasi (0 = tidak dibatasi).',
    )
    storage_quota_mb = models.PositiveIntegerField(
        default=500,
        help_text='Batas kapasitas media dalam MB (0 = tidak dibatasi).',
    )
    can_use_platform_bank = models.BooleanField(
        default=True,
        help_text='Mengizinkan organisasi memakai soal PLATFORM_PUBLIC secara read-only.',
    )
    features = models.JSONField(default=dict, blank=True)
    is_active = models.BooleanField(default=True)
    display_order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['display_order', 'price_idr', 'id']
        indexes = [
            models.Index(fields=['is_active', 'display_order'], name='idx_subplan_active_order'),
        ]

    def save(self, *args, **kwargs):
        if self.code:
            self.code = self.code.strip().upper()
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.code} - {self.name}'


class OrganizationSubscription(models.Model):
    class Status(models.TextChoices):
        TRIAL = 'TRIAL', 'Masa Uji Coba (Trial)'
        ACTIVE = 'ACTIVE', 'Aktif'
        PAST_DUE = 'PAST_DUE', 'Menunggu Pembayaran'
        EXPIRED = 'EXPIRED', 'Kedaluwarsa'
        CANCELLED = 'CANCELLED', 'Dibatalkan'

    organization = models.ForeignKey(
        'organizations.Organization',
        on_delete=models.CASCADE,
        related_name='subscriptions',
    )
    plan = models.ForeignKey(
        SubscriptionPlan,
        on_delete=models.PROTECT,
        related_name='subscriptions',
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.ACTIVE,
    )
    starts_at = models.DateTimeField(default=timezone.now)
    ends_at = models.DateTimeField(null=True, blank=True)
    seat_limit_override = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text='Override kuota peserta aktif (kosongkan untuk mengikuti plan).',
    )
    staff_limit_override = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text='Override kuota staf/admin aktif (kosongkan untuk mengikuti plan).',
    )
    exam_limit_override = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text='Override kuota ujian aktif (kosongkan untuk mengikuti plan).',
    )
    notes = models.TextField(blank=True, default='')
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name='created_org_subscriptions',
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-starts_at', '-id']
        indexes = [
            models.Index(
                fields=['organization', 'status', 'ends_at'],
                name='idx_orgsub_org_status_ends',
            ),
        ]

    @property
    def effective_max_participants(self) -> int:
        if self.seat_limit_override is not None:
            return self.seat_limit_override
        return self.plan.max_active_participants

    @property
    def effective_max_staff(self) -> int:
        if self.staff_limit_override is not None:
            return self.staff_limit_override
        return self.plan.max_staff_admins

    @property
    def effective_max_exams(self) -> int:
        if self.exam_limit_override is not None:
            return self.exam_limit_override
        return self.plan.max_exams

    def is_currently_valid(self, now=None) -> bool:
        now = now or timezone.now()
        if self.status not in {self.Status.ACTIVE, self.Status.TRIAL}:
            return False
        if self.starts_at and now < self.starts_at:
            return False
        if self.ends_at and now > self.ends_at:
            return False
        return True

    def __str__(self):
        return f'{self.organization.code} -> {self.plan.code} ({self.status})'


class B2CSubscriptionPlan(models.Model):
    """Periodic B2C subscription plan granting access to public packages/categories."""

    class BillingCycle(models.TextChoices):
        MONTHLY = 'MONTHLY', 'Bulanan (30 Hari)'
        QUARTERLY = 'QUARTERLY', 'Triwulan (90 Hari)'
        SEMESTER = 'SEMESTER', 'Semester (180 Hari)'
        ANNUAL = 'ANNUAL', 'Tahunan (365 Hari)'

    code = models.CharField(max_length=50, unique=True)
    slug = models.SlugField(max_length=80, unique=True)
    name = models.CharField(max_length=160)
    description = models.TextField(blank=True, default='')
    billing_cycle = models.CharField(
        max_length=20,
        choices=BillingCycle.choices,
        default=BillingCycle.MONTHLY,
    )
    duration_days = models.PositiveIntegerField(default=30)
    price_idr = models.PositiveIntegerField(default=0)
    original_price_idr = models.PositiveIntegerField(null=True, blank=True)
    highlights = models.JSONField(default=list, blank=True)
    includes_all_public_packages = models.BooleanField(
        default=False,
        help_text='Jika aktif, pelanggan mendapat akses ke seluruh ujian/paket publik B2C.',
    )
    included_packages = models.ManyToManyField(
        TryoutPackage,
        blank=True,
        related_name='b2c_plans',
    )
    included_categories = models.ManyToManyField(
        'questions.AssessmentCategory',
        blank=True,
        related_name='b2c_plans',
    )
    is_active = models.BooleanField(default=True)
    is_featured = models.BooleanField(default=False)
    display_order = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['display_order', 'price_idr', 'name']

    def __str__(self):
        return f'{self.name} ({self.billing_cycle}) - Rp{self.price_idr:,}'


class UserSubscription(models.Model):
    """Individual B2C user subscription instance with periodic validity window."""

    class Status(models.TextChoices):
        PENDING_PAYMENT = 'PENDING_PAYMENT', 'Menunggu Pembayaran'
        ACTIVE = 'ACTIVE', 'Aktif'
        EXPIRED = 'EXPIRED', 'Kedaluwarsa'
        CANCELLED = 'CANCELLED', 'Dibatalkan'

    invoice_number = models.CharField(max_length=40, unique=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='b2c_subscriptions',
    )
    plan = models.ForeignKey(
        B2CSubscriptionPlan,
        on_delete=models.PROTECT,
        related_name='user_subscriptions',
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING_PAYMENT,
    )
    total_idr = models.PositiveIntegerField(default=0)
    payment_provider = models.CharField(
        max_length=20,
        choices=Order.PaymentProvider.choices,
        default=Order.PaymentProvider.MANUAL,
    )
    payment_reference = models.CharField(max_length=120, blank=True, default='')
    customer_note = models.TextField(blank=True, default='')
    admin_note = models.TextField(blank=True, default='')
    starts_at = models.DateTimeField(null=True, blank=True)
    ends_at = models.DateTimeField(null=True, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name='approved_user_subscriptions',
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at', '-id']
        indexes = [
            models.Index(
                fields=['user', 'status', 'ends_at'],
                name='idx_usersub_user_status_ends',
            ),
        ]

    def is_currently_active(self, now=None) -> bool:
        now = now or timezone.now()
        if self.status != self.Status.ACTIVE:
            return False
        if self.starts_at and now < self.starts_at:
            return False
        if self.ends_at and now > self.ends_at:
            return False
        return True

    def __str__(self):
        return f'{self.invoice_number} ({self.user_id} -> {self.plan.code}: {self.status})'
