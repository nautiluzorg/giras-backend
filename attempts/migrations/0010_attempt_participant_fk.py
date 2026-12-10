import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def nullify_orphan_participant_ids(apps, schema_editor):
    """Clear any orphan Attempt.participant_id values before enforcing FK integrity."""
    Attempt = apps.get_model('attempts', 'Attempt')
    app_label, model_name = settings.AUTH_USER_MODEL.split('.')
    User = apps.get_model(app_label, model_name)

    valid_user_ids = set(User.objects.values_list('id', flat=True))
    orphan_attempt_ids = [
        attempt_id
        for attempt_id, pid in (
            Attempt.objects.exclude(participant_id__isnull=True).values_list('id', 'participant_id')
        )
        if pid not in valid_user_ids
    ]
    if orphan_attempt_ids:
        Attempt.objects.filter(id__in=orphan_attempt_ids).update(participant_id=None)


class Migration(migrations.Migration):

    dependencies = [
        ('attempts', '0009_attempt_exam_session_and_more'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RunPython(
            nullify_orphan_participant_ids,
            reverse_code=migrations.RunPython.noop,
        ),
        migrations.SeparateDatabaseAndState(
            database_operations=[],
            state_operations=[
                migrations.RemoveIndex(
                    model_name='attempt',
                    name='idx_attempt_exam_part_status',
                ),
                migrations.RemoveIndex(
                    model_name='attempt',
                    name='idx_attempt_part_started',
                ),
                migrations.RenameField(
                    model_name='attempt',
                    old_name='participant_id',
                    new_name='participant',
                ),
                migrations.AlterField(
                    model_name='attempt',
                    name='participant',
                    field=models.PositiveBigIntegerField(
                        blank=True,
                        db_column='participant_id',
                        db_index=True,
                        null=True,
                    ),
                ),
                migrations.AddIndex(
                    model_name='attempt',
                    index=models.Index(
                        fields=['exam', 'participant', 'status'],
                        name='idx_attempt_exam_part_status',
                    ),
                ),
                migrations.AddIndex(
                    model_name='attempt',
                    index=models.Index(
                        fields=['participant', '-started_at'],
                        name='idx_attempt_part_started',
                    ),
                ),
            ],
        ),
        migrations.AlterField(
            model_name='attempt',
            name='participant',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='attempts',
                to=settings.AUTH_USER_MODEL,
            ),
        ),
    ]
