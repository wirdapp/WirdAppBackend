import logging
from datetime import timedelta

import openai
from cachalot.api import cachalot_disabled
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext
from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from ai_assistant.assistant import answer
from ai_assistant.models import AIChatMessage
from core import util_methods
from core.models import Contest
from core.permissions import IsContestSuperAdmin
from core.serializers import PersonSerializer

logger = logging.getLogger(__name__)

LISTED_MESSAGES = 50


class AIChatMessageSerializer(serializers.ModelSerializer):
    author = PersonSerializer(source="person", read_only=True, fields=["username", "first_name", "last_name"])

    class Meta:
        model = AIChatMessage
        fields = ['id', 'role', 'content', 'created_at', 'author', 'proposal']


class ChatInputSerializer(serializers.Serializer):
    message = serializers.CharField(max_length=2000)


def _usage(contest):
    """The daily quota of the contest (UTC day), counted from the stored user messages"""
    day_start = timezone.now().replace(hour=0, minute=0, second=0, microsecond=0)  # now() is in UTC
    with cachalot_disabled():  # the quota must never be answered from a cache
        used = AIChatMessage.objects.filter(contest=contest, role=AIChatMessage.Role.USER,
                                            created_at__gte=day_start).count()
    limit = settings.AI_DAILY_MESSAGE_LIMIT
    return {"used": used, "limit": limit, "remaining": max(limit - used, 0),
            "resets_at": day_start + timedelta(days=1), "enabled": bool(settings.OPENAI_API_KEY)}


def _error(status_code, code, detail, **extra):
    return Response({"detail": detail, "code": code, **extra}, status=status_code)


class AIView(APIView):
    """Base of the AI endpoints: owner and super admins of the contest only"""
    permission_classes = [IsContestSuperAdmin]


class AIUsageView(AIView):
    def get(self, request, *args, **kwargs):
        return Response(_usage(util_methods.get_current_contest(request)))


class AIMessagesView(AIView):
    def get(self, request, *args, **kwargs):
        latest = (AIChatMessage.objects.filter(contest=util_methods.get_current_contest(request))
                  .select_related("person").order_by("-created_at", "-id")[:LISTED_MESSAGES])
        return Response({"results": AIChatMessageSerializer(list(latest)[::-1], many=True).data})


class AIChatView(AIView):
    def post(self, request, *args, **kwargs):
        contest = util_methods.get_current_contest(request)
        chat_input = ChatInputSerializer(data=request.data)
        chat_input.is_valid(raise_exception=True)
        if not settings.OPENAI_API_KEY:
            return _error(status.HTTP_503_SERVICE_UNAVAILABLE, "ai_not_configured",
                          gettext("The AI assistant is not configured on this server"))
        # The stored user message takes a slot of the quota, the contest row lock keeps concurrent requests from
        # taking the last one twice
        with transaction.atomic():
            Contest.objects.select_for_update().get(pk=contest.pk)
            current = _usage(contest)
            if not current["remaining"]:
                return _error(status.HTTP_429_TOO_MANY_REQUESTS, "ai_quota_exceeded",
                              gettext("The daily limit of AI messages of this contest is reached"), usage=current)
            user_message = AIChatMessage.objects.create(contest=contest, person=request.user,
                                                        role=AIChatMessage.Role.USER,
                                                        content=chat_input.validated_data["message"])
        try:
            content = answer(contest)  # outside of the transaction: nothing is locked while we wait for OpenAI
        except BaseException as error:  # BaseException: a worker stopped by gunicorn (SystemExit) refunds as well
            user_message.delete()  # the slot is given back
            if not isinstance(error, openai.OpenAIError):
                raise
            logger.warning("OpenAI request failed: %s", error)
            return _error(status.HTTP_502_BAD_GATEWAY, "ai_unavailable",
                          gettext("The AI assistant could not answer, please try again"))
        assistant_message = AIChatMessage.objects.create(contest=contest, role=AIChatMessage.Role.ASSISTANT,
                                                         content=content)
        return Response({"user_message": AIChatMessageSerializer(user_message).data,
                         "assistant_message": AIChatMessageSerializer(assistant_message).data,
                         "usage": _usage(contest)})
