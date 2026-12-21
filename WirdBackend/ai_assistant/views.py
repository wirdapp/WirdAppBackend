import uuid

from django.db import transaction
from django.http import Http404
from django.utils.translation import gettext
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from ai_assistant import proposals, service
from ai_assistant.models import AIChatMessage
from ai_assistant.serializers import AIChatMessageSerializer
from ai_assistant.throttles import AIChatThrottle
from core import util_methods
from core.permissions import IsContestSuperAdmin

DEFAULT_MESSAGES_LIMIT = 50
MAX_MESSAGES_LIMIT = 100
MAX_MESSAGE_CHARS = 2000


class AIView(APIView):
    """Base of the AI endpoints: owner and super admins of the contest only"""
    permission_classes = [IsContestSuperAdmin]


class AIUsageView(AIView):

    def get(self, request, *args, **kwargs):
        return Response(service.usage(util_methods.get_current_contest(request)))


class AIMessagesView(AIView):
    def get(self, request, *args, **kwargs):
        contest = util_methods.get_current_contest(request)
        try:
            limit = util_methods.parse_positive_int(request.query_params.get("limit", DEFAULT_MESSAGES_LIMIT),
                                                    MAX_MESSAGES_LIMIT, clamp=True)
        except ValueError:
            return Response({"detail": gettext("limit must be a positive number")}, status=status.HTTP_400_BAD_REQUEST)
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
        if len(message) > MAX_MESSAGE_CHARS:
            return Response({"detail": gettext("message must be at most %(maximum)d characters") % {
                "maximum": MAX_MESSAGE_CHARS}}, status=status.HTTP_400_BAD_REQUEST)
        try:
            user_message, assistant_message = service.chat(contest, request.user, message)
        except service.NotConfigured:
            return Response({"detail": gettext("The AI assistant is not configured on this server"),
                             "code": "ai_not_configured"}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        except service.QuotaExceeded as error:
            return Response({"detail": gettext("The daily limit of AI messages of this contest is reached"),
                             "code": "ai_quota_exceeded", "usage": error.usage},
                            status=status.HTTP_429_TOO_MANY_REQUESTS)
        except service.AssistantUnavailable:
            return Response({"detail": gettext("The AI assistant could not answer, please try again"),
                             "code": "ai_unavailable"}, status=status.HTTP_502_BAD_GATEWAY)
        return Response({"user_message": AIChatMessageSerializer(user_message).data,
                         "assistant_message": AIChatMessageSerializer(assistant_message).data,
                         "usage": service.usage(contest)})


class AIProposalView(APIView):
    """Base of the views that resolve a proposal: the assistant message of this contest, locked for the transaction"""
    permission_classes = [IsContestSuperAdmin]

    def post(self, request, message_id, *args, **kwargs):
        contest = util_methods.get_current_contest(request)
        try:
            message_id = uuid.UUID(str(message_id))
        except ValueError:
            raise Http404
        with transaction.atomic():
            message = (AIChatMessage.objects.select_for_update().filter(
                id=message_id, contest=contest, role=AIChatMessage.Role.ASSISTANT, proposal__isnull=False).first())
            if message is None:
                raise Http404
            return self.resolve(request, contest, message)

    def resolve(self, request, contest, message):
        raise NotImplementedError

    @staticmethod
    def conflict(code, detail, proposal):
        return Response({"detail": detail, "code": code, "proposal": proposal}, status=status.HTTP_409_CONFLICT)


class AIProposalApplyView(AIProposalView):
    """
    Creates the sections and criteria of a pending proposal in one transaction. Applying twice is harmless (the stored
    result is returned), a dismissed proposal can not be applied. It does not use the AI quota.
    """

    def resolve(self, request, contest, message):
        proposal = message.proposal
        if proposal.get("status") == proposals.DISMISSED:
            return self.conflict("proposal_dismissed", gettext("This proposal was dismissed"), proposal)
        if proposal.get("status") == proposals.APPLIED:
            return Response({"proposal": proposal})
        try:
            proposal = proposals.apply_proposal(contest, message, request.user)
        except proposals.ProposalInvalid as error:
            return Response({"detail": error.message, "errors": error.errors}, status=status.HTTP_400_BAD_REQUEST)
        return Response({"proposal": proposal})


class AIProposalDismissView(AIProposalView):
    """Marks a pending proposal as dismissed. Dismissing twice is harmless, an applied proposal can not be dismissed"""

    def resolve(self, request, contest, message):
        proposal = message.proposal
        if proposal.get("status") == proposals.APPLIED:
            return self.conflict("proposal_applied", gettext("This proposal was already applied"), proposal)
        if proposal.get("status") == proposals.PENDING:
            proposal = {**proposal, "status": proposals.DISMISSED}
            message.proposal = proposal
            message.save(update_fields=["proposal"])
        return Response({"proposal": proposal})
