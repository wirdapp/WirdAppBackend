# views.py

from django.db.models import Sum
from rest_framework import viewsets
from rest_framework.response import Response

from admin_panel.member_serializers import AdminPolymorphicPointRecordSerializer
from core import util_methods
from core.models import ContestPerson
from core.util_classes import CustomPermissionsMixin


class MemberPointRecordViewSet(CustomPermissionsMixin, viewsets.ModelViewSet):
    super_admin_allowed_methods = ['list', 'retrieve', 'create', 'update', 'partial_update', 'destroy']
    admin_allowed_methods = ['list', 'retrieve', 'create', 'update', 'partial_update', 'destroy']
    # TODO: Admin is only allowed to edit points of his Group students
    serializer_class = AdminPolymorphicPointRecordSerializer

    def list(self, request, *args, **kwargs):
        queryset = self.filter_queryset(self.get_queryset())
        serializer = self.get_serializer(queryset, many=True)
        total_points = queryset.aggregate(total_points=Sum('point_total'))["total_points"]
        return Response({"total_points": total_points, "points": serializer.data})

    def get_queryset(self):
        contest = util_methods.get_current_contest(request=self.request)
        user_id = self.kwargs.get("user_id")
        date = self.kwargs.get("date")
        return ContestPerson.objects.get(contest=contest, id=user_id).contest_person_points.filter(record_date=date)

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context['record_date'] = self.kwargs.get("date")
        context['person'] = self.kwargs.get("user_id")
        return context
