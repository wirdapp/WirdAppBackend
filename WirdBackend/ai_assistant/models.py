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
    proposal = models.JSONField(null=True, blank=True)  # structured proposal of an assistant message, null when none
    created_at = models.DateTimeField(auto_now_add=True)
    # what the answer cost (0 for a user message): the sum over the model requests of one answer, never sent to the API
    model_calls = models.IntegerField(default=0)
    prompt_tokens = models.IntegerField(default=0)
    cached_tokens = models.IntegerField(default=0)  # the part of prompt_tokens that OpenAI served from its prompt cache
    completion_tokens = models.IntegerField(default=0)

    class Meta:
        indexes = [models.Index(fields=['contest', 'created_at'])]

    def __str__(self):
        return f"{self.role} @ {self.contest.name}: {self.content[:50]}"
