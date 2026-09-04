from django.db import models


class Exam(models.Model):
    title = models.CharField(max_length=200)
    duration = models.PositiveIntegerField()
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return self.title

# Create your models here.
