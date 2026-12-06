from django.core.management.base import BaseCommand

from config.permissions import ensure_default_roles


class Command(BaseCommand):
    help = 'Create default RBAC groups (Participant, Author, Reviewer, Admin).'

    def handle(self, *args, **options):
        groups = ensure_default_roles()
        names = ', '.join(group.name for group in groups)
        self.stdout.write(self.style.SUCCESS(f'Default RBAC roles ready: {names}'))
