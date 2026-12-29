import datetime
from collections.abc import Mapping
import logging
from gettext import gettext

from django.db.models import Sum
from rest_framework import views
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from admin_panel.models import ContestCriterion, Section
from admin_panel.serializers import ContestPolymorphicCriterionSerializer, SectionSerializer
from core import util_methods, models_helper
from core.models import ContestPerson
from core.permissions import IsContestMember
from core.serializers import ContestSerializer, PersonSerializer
from core.util_classes import CustomPermissionsMixin, BulkCreateModelMixin, BulkUpdateModelMixin
from core.util_methods import get_current_contest_person
from member_panel.models import PointRecord
from member_panel.serializers import PolymorphicPointRecordSerializer
from drf_spectacular.utils import extend_schema, inline_serializer
from member_panel.api_schemas import announcements_api_response, leaderboard_api_response, UserResultsViewAPISchema

logger = logging.getLogger('django')


class MemberPointRecordViewSet(CustomPermissionsMixin, BulkCreateModelMixin, BulkUpdateModelMixin,
                               viewsets.ModelViewSet):
    member_allowed_methods = ['list', 'retrieve', 'create', 'update', 'partial_update', 'destroy', 'bulk_update']
    serializer_class = PolymorphicPointRecordSerializer

    def get_queryset(self):
        person = get_current_contest_person(self.request)
        date = self.kwargs.get("date")
        return PointRecord.objects.filter(person__id=person.id, record_date=date)

    def handle_exception(self, exc):
        # Temporary: find out why recording points fails. user_input is left out on purpose.
        data = self.request.data
        items = data if isinstance(data, list) else [data]
        sent = [{k: v for k, v in item.items() if k != 'user_input'} if hasattr(item, 'items') else item
                for item in items]
        logger.warning("PointRecordDebug %s %s user=%s error=%s sent=%s", self.request.method,
                       self.request.path, self.request.user.pk, getattr(exc, 'detail', exc), str(sent)[:1000])
        return super().handle_exception(exc)

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context['record_date'] = self.kwargs["date"]
        context['person'] = util_methods.get_current_contest_person(self.request).id
        return context

    def get_serializer(self, *args, **kwargs):
        # On update, silently ignore the body's criterion and type: a record can never be moved or retyped.
        instance = args[0] if args else None
        data = kwargs.get('data')
        if isinstance(instance, PointRecord) and isinstance(data, Mapping):
            data = data.copy()
            data['contest_criterion'] = str(instance.contest_criterion_id)
            data['resourcetype'] = instance._meta.object_name
            kwargs['data'] = data
        return super().get_serializer(*args, **kwargs)

    def perform_destroy(self, instance):
        # An empty partial update runs the same readonly-contest and recording-window checks as PATCH.
        self.get_serializer(instance, data={}, partial=True).is_valid(raise_exception=True)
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


class UserResultsView(views.APIView):
    permission_classes = [IsContestMember]

    @extend_schema(responses=UserResultsViewAPISchema)
    def get(self, request, *args, **kwargs):
        contest = util_methods.get_current_contest(request)
        contest_person = util_methods.get_current_contest_person(request)
        person_data = PersonSerializer(contest_person.person, fields=["username", "first_name", "last_name"]).data
        person_data.update({"id": contest_person.id})
        total_points = contest_person.contest_person_points.aggregate(total_points=Sum('point_total'))['total_points']
        scores = models_helper.get_person_points_by_criterion(contest_person).order_by("-point_total")
        start_date, end_date = util_methods.get_contest_and_request_related_start_and_end_date(request, contest)
        dates = util_methods.get_dates_between_two_dates(start_date, end_date)
        points_by_date = dict(models_helper.get_person_points_by_date(contest_person, dates, "-record_date")
                              .values_list('record_date', "points"))
        days = [{"index": i, "date": date.strftime("%Y-%m-%d"), "points": points_by_date.get(date, 0)}
                for i, date in enumerate(dates, start=1)]
        result = dict(person_data=person_data, total_points=total_points, days=days, scores=scores,
                      rank=models_helper.get_person_rank(contest_person))
        return Response(result)


class Leaderboard(views.APIView):
    permission_classes = [IsContestMember]

    @extend_schema(responses=leaderboard_api_response)
    def get(self, request, *args, **kwargs):
        contest = util_methods.get_current_contest(request)
        if not contest.show_standings:
            return Response(gettext("leaderboard is not available now"), 403)
        limit = request.query_params.get("limit", None)
        person_info = ["person__" + i for i in ["username", "first_name", "last_name", "profile_photo"]]
        leaderboard = models_helper.get_leaderboard(contest).values("id", "total_points", *person_info)
        if limit:
            leaderboard = leaderboard[:int(limit)]
        return Response(leaderboard)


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