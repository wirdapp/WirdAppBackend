import logging

import openai
from django.conf import settings
from django.utils.translation import gettext
from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from ai_assistant import assistant
from ai_assistant.models import AIChatMessage
from core import util_methods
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


def _error(status_code, code, detail, **extra):
    return Response({"detail": detail, "code": code, **extra}, status=status_code)


class AIView(APIView):
    """Base of the AI endpoints: owner and super admins of the contest only"""
    permission_classes = [IsContestSuperAdmin]


class AIUsageView(AIView):
    def get(self, request, *args, **kwargs):
        return Response(assistant.usage(util_methods.get_current_contest(request)))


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
        user_message = assistant.take_slot(contest, request.user, chat_input.validated_data["message"])
        if user_message is None:
            return _error(status.HTTP_429_TOO_MANY_REQUESTS, "ai_quota_exceeded",
                          gettext("The daily limit of AI messages of this contest is reached"),
                          usage=assistant.usage(contest))
        try:
            assistant_message = assistant.reply(user_message)
        except openai.OpenAIError as error:
            logger.warning("OpenAI request failed: %s", error)
            return _error(status.HTTP_502_BAD_GATEWAY, "ai_unavailable",
                          gettext("The AI assistant could not answer, please try again"))
        return Response({"user_message": AIChatMessageSerializer(user_message).data,
                         "assistant_message": AIChatMessageSerializer(assistant_message).data,
                         "usage": assistant.usage(contest)})
