from rest_framework.response import Response
from rest_framework.views import APIView

from core import util_methods
from core.permissions import IsContestAdmin


class StatsView(APIView):
    """A contest stats endpoint: calls its stats_service function with the URL arguments and the query params"""
    permission_classes = [IsContestAdmin]
    stats = None
    params = {}  # query param -> argument of `stats`, on top of the date range

    def get(self, request, contest_id, **kwargs):
        contest = util_methods.get_current_contest(request)
        for param, argument in {"start_date": "start_date", "end_date": "end_date", **self.params}.items():
            kwargs[argument] = request.query_params.get(param)
        return Response(self.stats(contest, **kwargs))
