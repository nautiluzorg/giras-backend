"""Management command to purge old operational logs per UU PDP data retention policy."""

from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from attempts.models import AttemptProctoringEvent
from billing.models import PaymentWebhookEvent


class Command(BaseCommand):
    help = (
        'Menghapus log operasional kedaluwarsa (AttemptProctoringEvent & PaymentWebhookEvent) '
        'sesuai kebijakan retensi data UU PDP tanpa menyentuh AuditLog, Order, atau skor ujian.'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--days',
            type=int,
            default=180,
            help='Usia minimum log dalam hari sebelum dihapus (minimal 30 hari, default 180).',
        )
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Hanya menampilkan jumlah baris yang akan dihapus tanpa mengubah database.',
        )

    def handle(self, *args, **options):
        days = int(options['days'])
        dry_run = bool(options['dry_run'])
        if days < 30:
            raise CommandError('Parameter --days minimal 30 hari demi keamanan audit operasional.')

        cutoff = timezone.now() - timedelta(days=days)
        proctoring_qs = AttemptProctoringEvent.objects.filter(occurred_at__lt=cutoff)
        webhook_qs = PaymentWebhookEvent.objects.filter(received_at__lt=cutoff)

        proctoring_count = proctoring_qs.count()
        webhook_count = webhook_qs.count()

        if dry_run:
            self.stdout.write(
                f'[DRY-RUN] Cutoff={cutoff.isoformat()} | '
                f'AttemptProctoringEvent={proctoring_count}, PaymentWebhookEvent={webhook_count}'
            )
            return

        deleted_proctoring, _ = proctoring_qs.delete()
        deleted_webhooks, _ = webhook_qs.delete()
        self.stdout.write(
            self.style.SUCCESS(
                f'Retensi selesai (cutoff={cutoff.isoformat()}): '
                f'AttemptProctoringEvent dihapus={deleted_proctoring}, '
                f'PaymentWebhookEvent dihapus={deleted_webhooks}.'
            )
        )
