from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from admin_panel import stats_service
from core import models_helper, util_methods
from core.models import ContestPerson
from core.permissions import IsContestAdmin


class StatsView(APIView):
    """Base of the contest stats endpoints: validates the common date range params and translates service errors"""
    permission_classes = [IsContestAdmin]
    stats = None  # the stats_service function of the endpoint, called with the contest and the date range

    def get(self, request, *args, **kwargs):
        contest = util_methods.get_current_contest(request)
        try:
            return Response(self.get_stats(contest, request, **kwargs))
        except stats_service.StatsValueError as error:
            return Response({"detail": str(error)}, status=status.HTTP_400_BAD_REQUEST)
        except stats_service.StatsNotFound as error:
            return Response({"detail": str(error)}, status=status.HTTP_404_NOT_FOUND)
        except stats_service.StatsForbidden as error:
            return Response({"detail": str(error)}, status=status.HTTP_403_FORBIDDEN)

    def date_range(self, request):
        return dict(start_date=request.query_params.get("start_date"), end_date=request.query_params.get("end_date"))

    def scope_groups(self, request):
        """The groups a plain admin is limited to, as in the older results and group leaderboard endpoints: the groups
        they administer. None (no limit) for the contest owner and the super admins."""
        if util_methods.get_current_user_contest_role(request) <= ContestPerson.ContestRole.SUPER_ADMIN:
            return None
        return models_helper.get_person_enrolled_groups(request)

    def get_stats(self, contest, request, **kwargs):
        return self.stats(contest, **self.date_range(request))


class StatsOverviewView(StatsView):
    stats = staticmethod(stats_service.contest_overview)


class StatsMembersView(StatsView):
    def get_stats(self, contest, request, **kwargs):
        params = request.query_params
        return stats_service.members_stats(
            contest, search=params.get("search"), ordering=params.get("ordering"), group_id=params.get("group"),
            page=params.get("page"), page_size=params.get("page_size"), scope_groups=self.scope_groups(request),
            **self.date_range(request))


class StatsMemberDetailView(StatsView):
    def get_stats(self, contest, request, **kwargs):
        return stats_service.member_detail_stats(contest, kwargs["contest_person_id"],
                                                 scope_groups=self.scope_groups(request), **self.date_range(request))


class StatsCriteriaView(StatsView):
    stats = staticmethod(stats_service.criteria_stats)


class StatsGroupsView(StatsView):
    def get_stats(self, contest, request, **kwargs):
        return stats_service.groups_stats(contest, scope_groups=self.scope_groups(request), **self.date_range(request))


class StatsCountriesView(StatsView):
    stats = staticmethod(stats_service.countries_stats)
