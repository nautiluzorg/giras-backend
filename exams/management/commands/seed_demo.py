from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction

from config.permissions import (
    ROLE_ADMIN,
    ROLE_AUTHOR,
    ROLE_PARTICIPANT,
    ROLE_REVIEWER,
    assign_role,
    ensure_default_roles,
)
from exams.models import AssessmentRevision, Exam
from exams.services import create_draft_revision, publish_assessment_revision
from questions.models import (
    AssessmentCategory,
    Question,
    QuestionBank,
    QuestionBankItem,
    QuestionVersion,
    QuestionVersionOption,
    Subject,
    Topic,
)

User = get_user_model()

DEMO_USERS = [
    ('admin_demo', 'admin@giras.local', ROLE_ADMIN, True),
    ('author_demo', 'author@giras.local', ROLE_AUTHOR, False),
    ('reviewer_demo', 'reviewer@giras.local', ROLE_REVIEWER, False),
    ('peserta_demo', 'peserta@giras.local', ROLE_PARTICIPANT, False),
]

DEMO_EXAM_TITLE = 'Tryout Demo GIRAS 2026'


class Command(BaseCommand):
    help = 'Seed idempotent local demo users (4 RBAC roles), sample questions, and a published exam.'

    @transaction.atomic
    def handle(self, *args, **options):
        ensure_default_roles()

        users_by_name = {}
        for username, email, role, is_staff in DEMO_USERS:
            user, created = User.objects.get_or_create(
                username=username,
                defaults={'email': email, 'is_staff': is_staff},
            )
            if created:
                user.set_password('password123')
                user.save(update_fields=['password'])
            assign_role(user, role)
            users_by_name[username] = user

        author = users_by_name['author_demo']
        admin = users_by_name['admin_demo']

        category, _ = AssessmentCategory.objects.get_or_create(
            code='DEMO-CAT',
            defaults={'name': 'Tryout Demo GIRAS'},
        )
        subject, _ = Subject.objects.get_or_create(
            code='DEMO-MAT',
            defaults={'name': 'Matematika & Penalaran'},
        )
        subject.categories.add(category)
        topic, _ = Topic.objects.get_or_create(
            subject=subject,
            code='DEMO-ALG',
            defaults={'name': 'Aljabar & Statistika Dasar'},
        )
        bank, _ = QuestionBank.objects.get_or_create(
            code='DEMO-BANK',
            defaults={'name': 'Bank Soal Demo GIRAS', 'owner': author},
        )
        bank.categories.add(category)

        sample_specs = [
            {
                'text': 'Jika 3x + 6 = 21, berapakah nilai x?',
                'type': Question.QuestionType.SINGLE_CHOICE,
                'difficulty': Question.Difficulty.EASY,
                'explanation': '3x = 21 - 6 = 15, sehingga x = 15 / 3 = 5.',
                'weight': Decimal('3.000'),
                'scoring_rule': 'SINGLE_CORRECT',
                'options': [
                    ('3', False),
                    ('5', True),
                    ('7', False),
                    ('9', False),
                ],
            },
            {
                'text': 'Pilih semua bilangan prima dari daftar berikut:',
                'type': Question.QuestionType.MULTIPLE_CHOICE,
                'difficulty': Question.Difficulty.MEDIUM,
                'explanation': 'Bilangan prima adalah bilangan > 1 yang hanya habis dibagi 1 dan dirinya sendiri: 2, 5, dan 7.',
                'weight': Decimal('4.000'),
                'scoring_rule': 'MULTI_SELECT_PARTIAL',
                'options': [
                    ('2', True),
                    ('5', True),
                    ('7', True),
                    ('9', False),
                ],
            },
            {
                'text': 'Jelaskan secara singkat perbedaan antara rata-rata (mean) dan median dalam statistika.',
                'type': Question.QuestionType.ESSAY,
                'difficulty': Question.Difficulty.MEDIUM,
                'explanation': 'Mean adalah jumlah seluruh nilai dibagi banyaknya data; median adalah nilai tengah setelah data diurutkan.',
                'weight': Decimal('3.000'),
                'scoring_rule': 'MANUAL',
                'options': [],
            },
        ]

        published_item_specs = []
        for idx, spec in enumerate(sample_specs, start=1):
            question = Question.objects.filter(
                exam__isnull=True,
                question_text=spec['text'],
            ).first()
            if question is None:
                question = Question.objects.create(
                    exam=None,
                    question_text=spec['text'],
                    order=idx,
                    question_type=spec['type'],
                    difficulty=spec['difficulty'],
                    explanation=spec['explanation'],
                    category=category,
                    subject=subject,
                    topic=topic,
                    author=author,
                )
            QuestionBankItem.objects.get_or_create(
                bank=bank,
                question=question,
                defaults={'added_by': author},
            )

            version = question.versions.filter(version_number=1).first()
            if version is None:
                version = QuestionVersion.objects.create(
                    question=question,
                    version_number=1,
                    workflow_status=QuestionVersion.WorkflowStatus.PUBLISHED,
                    question_text=spec['text'],
                    explanation=spec['explanation'],
                    question_type=spec['type'],
                    difficulty=spec['difficulty'],
                    category=category,
                    subject=subject,
                    topic=topic,
                    author=author,
                )
                QuestionVersionOption.objects.bulk_create([
                    QuestionVersionOption(
                        version=version,
                        option_text=opt_text,
                        order=opt_order,
                        is_correct=is_correct,
                    )
                    for opt_order, (opt_text, is_correct) in enumerate(spec['options'], start=1)
                ])

            published_item_specs.append({
                'question_version': version,
                'weight': spec['weight'],
                'scoring_rule': spec['scoring_rule'],
            })

        exam, _ = Exam.objects.get_or_create(
            title=DEMO_EXAM_TITLE,
            defaults={'duration': 30, 'is_active': True},
        )
        has_published = exam.revisions.filter(
            status=AssessmentRevision.Status.PUBLISHED
        ).exists()
        if not has_published:
            draft_rev = create_draft_revision(exam, created_by=admin)
            publish_assessment_revision(draft_rev, item_specs=published_item_specs)

        self.stdout.write(self.style.SUCCESS('Demo data GIRAS siap digunakan!'))
        self.stdout.write('Akun demo lokal (password: password123):')
        for username, _, role, _ in DEMO_USERS:
            self.stdout.write(f'  - {username} ({role})')
        self.stdout.write(f'Exam published siap uji: #{exam.id} "{exam.title}" ({exam.duration} menit)')
