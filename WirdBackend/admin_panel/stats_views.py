from rest_framework.response import Response
from rest_framework.views import APIView

from admin_panel import stats_service
from core import models_helper, util_methods
from core.models import ContestPerson
from core.permissions import IsContestAdmin


class StatsView(APIView):
    """Base of the contest stats endpoints: answers with `stats` over the contest for the requested date range"""
    permission_classes = [IsContestAdmin]
    stats = None  # the stats_service function of the endpoint

    def get_arguments(self):
        """The arguments of `stats` taken from the query params"""
        params = self.request.query_params
        return {"start_date": params.get("start_date"), "end_date": params.get("end_date")}

    def get(self, request, contest_id, **kwargs):
        contest = util_methods.get_current_contest(request)
        # a plain admin only sees the groups they administer, as in the results endpoints
        if util_methods.get_current_user_contest_role(request) > ContestPerson.ContestRole.SUPER_ADMIN:
            kwargs["scope_groups"] = models_helper.get_person_enrolled_groups(request)
        return Response(self.stats(contest, **self.get_arguments(), **kwargs))


class OverviewStatsView(StatsView):
    stats = staticmethod(stats_service.contest_overview)


class MembersStatsView(StatsView):
    stats = staticmethod(stats_service.members_stats)

    def get_arguments(self):
        params = self.request.query_params
        return {**super().get_arguments(), "search": params.get("search"), "ordering": params.get("ordering"),
                "group_id": params.get("group"), "page": params.get("page"), "page_size": params.get("page_size")}


class MemberDetailStatsView(StatsView):
    stats = staticmethod(stats_service.member_detail_stats)


class CriteriaStatsView(StatsView):
    stats = staticmethod(stats_service.criteria_stats)


class GroupsStatsView(StatsView):
    stats = staticmethod(stats_service.groups_stats)


class CountriesStatsView(StatsView):
    stats = staticmethod(stats_service.countries_stats)
