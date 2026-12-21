import uuid

from django.db import models


class AIChatMessage(models.Model):
    """One message of the contest's AI assistant thread, shared by the contest owner and super admins"""

    class Role(models.TextChoices):
        USER = 'user'
        ASSISTANT = 'assistant'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    contest = models.ForeignKey('core.Contest', on_delete=models.CASCADE, related_name='ai_chat_messages')
    person = models.ForeignKey('core.Person', on_delete=models.SET_NULL, null=True, blank=True,
                               related_name='ai_chat_messages')  # null for the assistant
    role = models.CharField(max_length=9, choices=Role.choices)
    content = models.TextField()
    tool_calls = models.JSONField(default=list, blank=True)  # [{"name": ..., "args": {...}, "ok": bool}], for debugging
    proposal = models.JSONField(null=True, blank=True)  # reserved for the actions the assistant will propose
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        indexes = [models.Index(fields=['contest', 'created_at'])]

    def __str__(self):
        return f"{self.role} @ {self.contest.name}: {self.content[:50]}"
