from django.db import models

from exams.models import Exam


class Question(models.Model):
    exam = models.ForeignKey(
        Exam,
        on_delete=models.CASCADE,
        related_name='questions',
    )

    question_text = models.TextField()

    order = models.PositiveIntegerField()

    is_active = models.BooleanField(default=True)

    def __str__(self):
        return f'{self.exam.title} - Question {self.order}'



class QuestionOption(models.Model):
    question = models.ForeignKey(
        Question,
        on_delete=models.CASCADE,
        related_name='options',
    )

    option_text = models.TextField()

    order = models.PositiveIntegerField()

    is_correct = models.BooleanField(default=False)

    def __str__(self):
        return f'{self.question} - Option {self.order}'











# Create your models here.
