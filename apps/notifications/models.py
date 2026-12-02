import uuid

from django.db import models


class ScheduledJobRun(models.Model):
    class Status(models.TextChoices):
        SUCCESS = "SUCCESS", "Success"
        FAILED = "FAILED", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    job_name = models.CharField(max_length=64)
    run_period_key = models.CharField(
        max_length=32,
        help_text="Idempotency key, e.g., ISO week '2026-W48'.",
    )
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.SUCCESS)
    summary = models.JSONField(default=dict, blank=True)
    ran_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-ran_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["job_name", "run_period_key"],
                name="uq_job_run_period",
            ),
        ]

    def __str__(self):
        return f"{self.job_name} ({self.run_period_key}) — {self.status}"
