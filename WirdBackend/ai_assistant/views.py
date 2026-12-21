import uuid

from django.conf import settings
from django.http import Http404
from django.utils.translation import gettext
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from ai_assistant import service
from ai_assistant.models import AIChatMessage
from ai_assistant.serializers import AIChatMessageSerializer
from ai_assistant.throttles import AIChatThrottle
from core import util_methods
from core.permissions import IsContestSuperAdmin

DEFAULT_MESSAGES_LIMIT = 50
MAX_MESSAGES_LIMIT = 100


class AIView(APIView):
    """Base of the AI endpoints: owner and super admins of the contest only"""
    permission_classes = [IsContestSuperAdmin]

    def initial(self, request, *args, **kwargs):
        # the url converter is a plain str: a malformed contest id would otherwise be a 500 in the permission check
        try:
            uuid.UUID(str(kwargs.get("contest_id")))
        except ValueError:
            raise Http404
        super().initial(request, *args, **kwargs)


class AIUsageView(AIView):

    def get(self, request, *args, **kwargs):
        return Response(service.usage(util_methods.get_current_contest(request)))


class AIMessagesView(AIView):
    def get(self, request, *args, **kwargs):
        contest = util_methods.get_current_contest(request)
        try:
            limit = int(request.query_params.get("limit", DEFAULT_MESSAGES_LIMIT))
            if limit < 1:
                raise ValueError
        except ValueError:
            return Response({"detail": gettext("limit must be a positive number")}, status=status.HTTP_400_BAD_REQUEST)
        limit = min(limit, MAX_MESSAGES_LIMIT)
        latest = (AIChatMessage.objects.filter(contest=contest).select_related("person")
                  .order_by("-created_at", "-id")[:limit])
        return Response({"results": AIChatMessageSerializer(list(latest)[::-1], many=True).data})


class AIChatView(AIView):
    throttle_classes = [AIChatThrottle]

    def post(self, request, *args, **kwargs):
        contest = util_methods.get_current_contest(request)
        message = request.data.get("message") if isinstance(request.data, dict) else None
        if not isinstance(message, str) or not message.strip():
            return Response({"detail": gettext("message must not be empty")}, status=status.HTTP_400_BAD_REQUEST)
        message = message.strip()
        if len(message) > settings.AI_MAX_MESSAGE_CHARS:
            return Response({"detail": gettext("message must be at most %(maximum)d characters") % {
                "maximum": settings.AI_MAX_MESSAGE_CHARS}}, status=status.HTTP_400_BAD_REQUEST)
        try:
            user_message, assistant_message = service.chat(contest, request.user, message)
        except service.NotConfigured:
            return Response({"detail": gettext("The AI assistant is not configured on this server"),
                             "code": "ai_not_configured"}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        except service.QuotaExceeded as error:
            return Response({"detail": gettext("The daily limit of AI messages of this contest is reached"),
                             "code": "ai_quota_exceeded", "usage": error.usage}, status=status.HTTP_429_TOO_MANY_REQUESTS)
        except service.AssistantUnavailable:
            return Response({"detail": gettext("The AI assistant could not answer, please try again"),
                             "code": "ai_unavailable"}, status=status.HTTP_502_BAD_GATEWAY)
        return Response({"user_message": AIChatMessageSerializer(user_message).data,
                         "assistant_message": AIChatMessageSerializer(assistant_message).data,
                         "usage": service.usage(contest)})
