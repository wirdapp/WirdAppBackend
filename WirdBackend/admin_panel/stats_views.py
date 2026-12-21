import uuid

from django.http import Http404
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from admin_panel import stats_service
from core import util_methods
from core.permissions import IsContestAdmin


class StatsView(APIView):
    """Base of the contest stats endpoints: validates the common date range params and translates service errors"""
    permission_classes = [IsContestAdmin]

    def initial(self, request, *args, **kwargs):
        # the url converter is a plain str: a malformed contest id would otherwise be a 500 in the permission check
        try:
            uuid.UUID(str(kwargs.get("contest_id")))
        except ValueError:
            raise Http404
        super().initial(request, *args, **kwargs)

    def get(self, request, *args, **kwargs):
        contest = util_methods.get_current_contest(request)
        try:
            return Response(self.get_stats(contest, request, **kwargs))
        except stats_service.StatsValueError as error:
            return Response({"detail": str(error)}, status=status.HTTP_400_BAD_REQUEST)
        except stats_service.StatsNotFound as error:
            return Response({"detail": str(error)}, status=status.HTTP_404_NOT_FOUND)

    def date_range(self, request):
        return dict(start_date=request.query_params.get("start_date"), end_date=request.query_params.get("end_date"))

    def get_stats(self, contest, request, **kwargs):
        raise NotImplementedError


class StatsOverviewView(StatsView):
    def get_stats(self, contest, request, **kwargs):
        return stats_service.contest_overview(contest, **self.date_range(request))


class StatsMembersView(StatsView):
    def get_stats(self, contest, request, **kwargs):
        params = request.query_params
        return stats_service.members_stats(
            contest, search=params.get("search"), ordering=params.get("ordering"), group=params.get("group"),
            page=params.get("page"), page_size=params.get("page_size"), **self.date_range(request))


class StatsMemberDetailView(StatsView):
    def get_stats(self, contest, request, **kwargs):
        return stats_service.member_detail_stats(contest, kwargs["contest_person_id"], **self.date_range(request))


class StatsCriteriaView(StatsView):
    def get_stats(self, contest, request, **kwargs):
        return stats_service.criteria_stats(contest, **self.date_range(request))


class StatsGroupsView(StatsView):
    def get_stats(self, contest, request, **kwargs):
        return stats_service.groups_stats(contest, **self.date_range(request))


class StatsCountriesView(StatsView):
    def get_stats(self, contest, request, **kwargs):
        return stats_service.countries_stats(contest, **self.date_range(request))
