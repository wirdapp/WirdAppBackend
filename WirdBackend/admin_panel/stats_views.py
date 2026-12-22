from rest_framework.response import Response
from rest_framework.views import APIView

from core import models_helper, util_methods
from core.models import ContestPerson
from core.permissions import IsContestAdmin


class StatsView(APIView):
    """A contest stats endpoint: calls its stats_service function with the URL arguments and the query params"""
    permission_classes = [IsContestAdmin]
    stats = None
    params = {}  # query param -> argument of `stats`, on top of the date range
    scoped = False  # whether a plain admin only sees the groups they administer, as in the results endpoints

    def get(self, request, contest_id, **kwargs):
        contest = util_methods.get_current_contest(request)
        for param, argument in {"start_date": "start_date", "end_date": "end_date", **self.params}.items():
            kwargs[argument] = request.query_params.get(param)
        if self.scoped and util_methods.get_current_user_contest_role(request) > ContestPerson.ContestRole.SUPER_ADMIN:
            kwargs["scope_groups"] = models_helper.get_person_enrolled_groups(request)
        return Response(self.stats(contest, **kwargs))
