import datetime
from collections.abc import Mapping
from gettext import gettext

from rest_framework import views
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from admin_panel import member_views as admin_member_views
from admin_panel.models import ContestCriterion, Section
from admin_panel.serializers import ContestPolymorphicCriterionSerializer, SectionSerializer
from core import util_methods, models_helper
from core.models import ContestPerson
from core.permissions import IsContestMember
from core.serializers import ContestSerializer
from core.util_classes import CustomPermissionsMixin, BulkCreateModelMixin, BulkUpdateModelMixin
from core.util_methods import get_current_contest_person
from member_panel.models import PointRecord
from member_panel.serializers import PolymorphicPointRecordSerializer, PointRecordSerializer
from drf_spectacular.utils import extend_schema, inline_serializer
from member_panel.api_schemas import announcements_api_response, leaderboard_api_response

class MemberPointRecordViewSet(CustomPermissionsMixin, BulkCreateModelMixin, BulkUpdateModelMixin,
                               viewsets.ModelViewSet):
    member_allowed_methods = ['list', 'retrieve', 'create', 'update', 'partial_update', 'destroy', 'bulk_update']
    serializer_class = PolymorphicPointRecordSerializer

    def get_queryset(self):
        person = get_current_contest_person(self.request)
        date = self.kwargs.get("date")
        return PointRecord.objects.filter(person__id=person.id, record_date=date)

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context['record_date'] = self.kwargs["date"]
        context['person'] = util_methods.get_current_contest_person(self.request).id
        return context

    def get_serializer(self, *args, **kwargs):
        # On update the stored record is authoritative: its own criterion and type are used, and any
        # `contest_criterion` / `resourcetype` in the body are silently ignored (a record can never be
        # moved to another criterion or turned into another type). Creation is not affected.
        instance = args[0] if args else None
        data = kwargs.get('data')
        if isinstance(instance, PointRecord) and isinstance(data, Mapping):
            data = data.copy()
            data['contest_criterion'] = str(instance.contest_criterion_id)
            data['resourcetype'] = instance._meta.object_name
            kwargs['data'] = data
        return super().get_serializer(*args, **kwargs)

    def perform_destroy(self, instance):
        # Same rules as PATCH/PUT: no changes in a readonly contest or outside the allowed recording window.
        rules = PointRecordSerializer(context=self.get_serializer_context())
        try:
            rules.validate({})
            rules.validate_record_date(instance.record_date)
        except ValidationError as e:
            errors = e.detail if isinstance(e.detail, dict) else {"record_date": e.detail}
            raise ValidationError({field: msgs if isinstance(msgs, list) else [msgs] for field, msgs in errors.items()})
        instance.delete()

    @action(detail=False, methods=['patch', 'put'])
    def bulk_update(self, request, *args, **kwargs):
        if request.method == "PATCH":
            kwargs["partial"] = True
        return super().bulk_update(request, *args, **kwargs)


class ContestCriteriaViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = ContestPolymorphicCriterionSerializer
    permission_classes = [IsContestMember]

    def get_queryset(self):
        contest = util_methods.get_current_contest(self.request)
        return ContestCriterion.objects.filter(contest=contest).order_by('section__position', "order_in_section")


class ContestSectionsViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = SectionSerializer
    permission_classes = [IsContestMember]

    def get_queryset(self):
        contest = util_methods.get_current_contest(self.request)
        return Section.objects.filter(contest=contest)


class UserResultsView(admin_member_views.UserResultsView):
    permission_classes = [IsContestMember]

    def get_user_id(self, request, **kwargs):
        return util_methods.get_current_contest_person(request).id

    def is_allowed(self, request, member_id):
        return True # User can always see his results

class Leaderboard(admin_member_views.Leaderboard):
    permission_classes = [IsContestMember]

    @extend_schema(responses=leaderboard_api_response)
    def get(self, request, *args, **kwargs):
        contest = util_methods.get_current_contest(request)
        if contest.show_standings:
            return super(Leaderboard, self).get(request, *args, **kwargs)
        else:
            return Response(gettext("leaderboard is not available now"), 403)


class AnnouncementsView(views.APIView):
    permission_classes = [IsContestMember]

    @extend_schema(responses=announcements_api_response)
    def get(self, request, *args, **kwargs):
        contest = util_methods.get_current_contest(request)
        results = []
        contest_announcements = contest.announcements
        for announcement in contest_announcements:
            announcement.update({"source": "contest"})
            results.append(announcement)
        groups = models_helper.get_person_enrolled_groups(request).values("name", 'announcements')
        for group in list(groups):
            [ann.update(source=group["name"]) for ann in group["announcements"]]
            results.extend(group["announcements"])
        return Response(results)