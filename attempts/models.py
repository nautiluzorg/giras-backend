from django.db import models
from exams.models import Exam


class Attempt(models.Model):

    class Status(models.TextChoices):
        IN_PROGRESS = 'IN_PROGRESS', 'In Progress'
        SUBMITTED = 'SUBMITTED', 'Submitted'
        EXPIRED = 'EXPIRED', 'Expired'

    exam = models.ForeignKey(
        Exam,
        on_delete=models.PROTECT,
        related_name='attempts',
    )

    participant_id = models.PositiveBigIntegerField(
        null=True,
        blank=True,
    )

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.IN_PROGRESS,
    )

    started_at = models.DateTimeField(
        auto_now_add=True,
    )

    finished_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    def __str__(self):
        return f'Attempt #{self.id} - {self.exam.title}'

# Create your models here.
