"""
Provides a set of pluggable permission policies.
"""
import logging

from allauth.account.models import EmailAddress
from rest_framework.permissions import BasePermission, SAFE_METHODS

from admin_panel.models import Group, ContestPersonGroup
from core import util_methods, models_helper
from core.util_methods import is_person_role_in_contest
from allauth.socialaccount.models import SocialAccount

logger = logging.getLogger(__name__)


class IsContestMember(BasePermission):
    def has_permission(self, request, view):
        return is_person_role_in_contest(request, [3, 2, 1, 0])


class IsContestAdmin(BasePermission):
    def has_permission(self, request, view):
        return is_person_role_in_contest(request, [2, 1, 0])


class IsContestSuperAdmin(BasePermission):
    def has_permission(self, request, view):
        return is_person_role_in_contest(request, [1, 0])


class IsAuthenticatedAndReadOnly(BasePermission):
    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated and request.method in SAFE_METHODS)


class IsContestOwner(BasePermission):
    def has_permission(self, request, view):
        return is_person_role_in_contest(request, [0])


class IsGroupAdmin(BasePermission):
    def has_permission(self, request, view):
        group_id = view.kwargs.get("group_pk")
        managed_groups = models_helper.get_person_enrolled_groups(request)
        return managed_groups.filter(id=group_id).exists()


class CanManageGroupMembers(BasePermission):
    """
    Allows adding/removing members of a group: the contest owner, contest super admins, and people whose
    role in *this* group is group admin. Plain group members (and admins who are only members of the group) are denied.
    """

    def has_permission(self, request, view):
        contest = util_methods.get_current_contest(request)
        group_id = view.kwargs.get("group_pk")
        role = util_methods.get_current_user_contest_role(request)
        if role not in [0, 1, 2, 3]:
            return False
        if not Group.objects.filter(id=group_id, contest=contest).exists():
            return False
        if role <= 1:
            return True
        return ContestPersonGroup.objects.filter(group_id=group_id, group_role=ContestPersonGroup.GroupRole.ADMIN,
                                                 contest_person__person=request.user,
                                                 contest_person__contest=contest).exists()


class NoPermission(BasePermission):
    def has_permission(self, request, view):
        return False


class EmailVerified(BasePermission):
    def has_permission(self, request, view):
        user = request.user
        return (
                EmailAddress.objects.filter(user=user, verified=True).exists()
                or SocialAccount.objects.filter(user=user).exists()
        )
