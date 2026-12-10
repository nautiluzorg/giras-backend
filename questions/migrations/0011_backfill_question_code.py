from django.db import migrations


def backfill_question_codes(apps, schema_editor):
    Question = apps.get_model('questions', 'Question')
    existing_codes = set(
        Question.objects.exclude(code__isnull=True)
        .exclude(code='')
        .values_list('code', flat=True)
    )
    to_update = []
    for question in Question.objects.filter(code__isnull=True).order_by('pk'):
        candidate = f'Q-{question.pk:06d}'
        suffix = 1
        while candidate in existing_codes:
            candidate = f'Q-{question.pk:06d}-{suffix}'
            suffix += 1
        existing_codes.add(candidate)
        question.code = candidate
        to_update.append(question)
    if to_update:
        Question.objects.bulk_update(to_update, ['code'])

    empty_qs = Question.objects.filter(code='').order_by('pk')
    empty_updates = []
    for question in empty_qs:
        candidate = f'Q-{question.pk:06d}'
        suffix = 1
        while candidate in existing_codes:
            candidate = f'Q-{question.pk:06d}-{suffix}'
            suffix += 1
        existing_codes.add(candidate)
        question.code = candidate
        empty_updates.append(question)
    if empty_updates:
        Question.objects.bulk_update(empty_updates, ['code'])


class Migration(migrations.Migration):
    dependencies = [
        ('questions', '0010_question_code_nullable_and_metadata'),
    ]

    operations = [
        migrations.RunPython(backfill_question_codes, reverse_code=migrations.RunPython.noop),
    ]
