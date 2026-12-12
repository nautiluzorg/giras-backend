from django.conf import settings
from django.db import models
from django.utils import timezone

DEFAULT_READINESS_DISCLAIMERS = {
    'PHYSICAL_FITNESS': (
        'Pencatatan latihan kebugaran/kesamaptaan mandiri ini adalah alat bantu persiapan; '
        'bukan pengganti tes jasmani resmi instansi penyelenggara.'
    ),
    'DOCUMENT_INTERVIEW': (
        'Daftar periksa berkas dan refleksi wawancara ini bersifat pendukung persiapan; '
        'selalu verifikasi persyaratan resmi instansi pada periode seleksi berjalan.'
    ),
    'ACADEMIC_PORTFOLIO': (
        'Alat bantu pemetaan kesiapan nilai rapor dan prestasi (non-CBT). '
        'SNBP adalah seleksi berbasis prestasi, bukan ujian CBT, dan hasil pemetaan bukan jaminan kelulusan.'
    ),
    'HEALTH_AWARENESS': (
        'Catatan informasi kesiapan pemeriksaan kesehatan bersifat edukatif/persiapan mandiri; '
        'bukan diagnosis atau penilaian medis profesional.'
    ),
    'GENERAL': (
        'Modul pendukung persiapan non-CBT GIRAS bersifat edukatif dan pencatatan mandiri, '
        'bukan pengganti tahapan seleksi resmi.'
    ),
}


class ReadinessTrack(models.Model):
    """Configurable non-CBT readiness track (fitness logbook, SNBP grade mapper, checklists)."""

    class CategoryType(models.TextChoices):
        PHYSICAL_FITNESS = 'PHYSICAL_FITNESS', 'Latihan Kesamaptaan / Kebugaran'
        DOCUMENT_INTERVIEW = 'DOCUMENT_INTERVIEW', 'Checklist Berkas & Wawancara'
        ACADEMIC_PORTFOLIO = 'ACADEMIC_PORTFOLIO', 'Pemetaan Rapor & Prestasi (SNBP)'
        HEALTH_AWARENESS = 'HEALTH_AWARENESS', 'Persiapan Pemeriksaan Kesehatan'
        GENERAL = 'GENERAL', 'Persiapan Umum Non-CBT'

    slug = models.SlugField(max_length=100, unique=True)
    title = models.CharField(max_length=200)
    category_type = models.CharField(
        max_length=30,
        choices=CategoryType.choices,
        default=CategoryType.GENERAL,
    )
    description = models.TextField(blank=True, default='')
    disclaimer_text = models.TextField(
        blank=True,
        default='',
        help_text='Kosongkan untuk memakai disclaimer Bagian 14 standar sesuai category_type.',
    )
    is_active = models.BooleanField(default=True)
    display_order = models.PositiveIntegerField(default=1)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name='created_readiness_tracks',
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['display_order', 'title']

    def get_effective_disclaimer(self) -> str:
        custom = (self.disclaimer_text or '').strip()
        if custom:
            return custom
        return DEFAULT_READINESS_DISCLAIMERS.get(
            self.category_type,
            DEFAULT_READINESS_DISCLAIMERS['GENERAL'],
        )

    def __str__(self):
        return self.title


class ReadinessMetricDefinition(models.Model):
    """Configurable metric or checklist item belonging to a ReadinessTrack."""

    class MetricType(models.TextChoices):
        NUMERIC = 'NUMERIC', 'Numerik / Progres Kuantitatif'
        CHECKLIST = 'CHECKLIST', 'Checklist (Selesai / Belum)'
        GRADE_AVG = 'GRADE_AVG', 'Nilai Rapor / Rata-Rata (0–100)'

    track = models.ForeignKey(
        ReadinessTrack,
        on_delete=models.CASCADE,
        related_name='metrics',
    )
    code = models.CharField(max_length=60)
    name = models.CharField(max_length=180)
    metric_type = models.CharField(
        max_length=20,
        choices=MetricType.choices,
        default=MetricType.NUMERIC,
    )
    unit = models.CharField(max_length=40, blank=True, default='')
    target_value = models.DecimalField(
        max_digits=10,
        decimal_places=3,
        null=True,
        blank=True,
    )
    higher_is_better = models.BooleanField(
        default=True,
        help_text='False jika angka lebih rendah lebih baik (mis. waktu tempuh shuttle run).',
    )
    guidance = models.TextField(blank=True, default='')
    display_order = models.PositiveIntegerField(default=1)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['track_id', 'display_order', 'id']
        constraints = [
            models.UniqueConstraint(
                fields=['track', 'code'],
                name='uniq_readiness_metric_track_code',
            ),
        ]

    def __str__(self):
        return f'{self.track.slug}:{self.code}'


class ParticipantReadinessEntry(models.Model):
    """Self-logged participant progress record for a ReadinessMetricDefinition."""

    participant = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='readiness_entries',
    )
    metric = models.ForeignKey(
        ReadinessMetricDefinition,
        on_delete=models.CASCADE,
        related_name='entries',
    )
    recorded_date = models.DateField(default=timezone.localdate)
    period_label = models.CharField(
        max_length=60,
        blank=True,
        default='',
        help_text='Label periode opsional (mis. Semester 1, Minggu 4).',
    )
    numeric_value = models.DecimalField(
        max_digits=10,
        decimal_places=3,
        null=True,
        blank=True,
    )
    is_completed = models.BooleanField(default=False)
    notes = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-recorded_date', '-id']
        indexes = [
            models.Index(
                fields=['participant', 'metric', '-recorded_date'],
                name='idx_readiness_entry_user_met',
            ),
        ]

    def __str__(self):
        return f'User #{self.participant_id} - {self.metric.code} ({self.recorded_date})'
