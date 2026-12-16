import uuid
from django.conf import settings
from django.db import models


class Submission(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    object_id = models.UUIDField(null=True, unique=True)
    filename = models.CharField(max_length=255)
    declared_format = models.CharField(max_length=32)
    created_at = models.DateTimeField(auto_now_add=True)
    response = models.JSONField(default=dict)
    http_status = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["-created_at"]
