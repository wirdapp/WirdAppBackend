from datetime import timedelta, datetime

from allauth.account.internal.userkit import user_email
from django.core.exceptions import ValidationError as DjangoValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404
from rest_framework import exceptions

from core.models import ContestPerson, Contest


def get_dates_between_two_dates(start, end):
    if isinstance(start, str):
        start = datetime.strptime(start, "%Y-%m-%d").date()
    if isinstance(end, str):
        end = datetime.strptime(end, "%Y-%m-%d").date()
    return [start + timedelta(days=d) for d in range((end - start).days)]


def parse_positive_int(value, maximum=None, clamp=False):
    """int(value) when it is at least 1 and at most `maximum` (cut down to it when `clamp`), else ValueError"""
    number = int(value)
    if number < 1 or (maximum and number > maximum and not clamp):
        raise ValueError(value)
    return min(number, maximum or number)


def to_int(value):
    """int(float(value)) so that 3, "3" and 3.0 are all accepted, None when it is not a finite number"""
    try:
        return int(float(value))
    except (TypeError, ValueError, OverflowError):
        return None


def utc_iso(value):
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


def get_username(request):
    return request.user.username


def get_current_contest(request):
    contest_id = ""
    if hasattr(request, "parser_context"):
        contest_id = request.parser_context.get("kwargs").get("contest_id")
    elif hasattr(request, "kwargs"):
        contest_id = request.kwargs.get("contest_id")
    try:
        return get_object_or_404(Contest, id=contest_id)
    except DjangoValidationError:  # not a UUID: such a contest cannot exist
        raise Http404


def get_current_user_contest_role(request):
    contest = get_current_contest(request)
    user = request.user
    try:
        return ContestPerson.objects.get(person=user, contest=contest).contest_role
    except Exception as e:
        if request.authenticators and not request.successful_authenticator:
            raise exceptions.NotAuthenticated()
        raise exceptions.PermissionDenied(detail=str(e))


def get_current_contest_person(request):
    contest_id = get_current_contest(request)
    username = get_username(request)
    try:
        return ContestPerson.objects.get(person__username=username, contest_id=contest_id)
    except Exception as e:
        if request.authenticators and not request.successful_authenticator:
            raise exceptions.NotAuthenticated()
        raise exceptions.PermissionDenied(detail=str(e))


def is_person_role_in_contest(request, expected_roles):
    current_contest_role = get_current_user_contest_role(request)
    return bool(current_contest_role in expected_roles)


def get_social_callback_url(request, view, social_app):
    redirect_uri = request.data.get("redirect_uri")
    if redirect_uri:
        return redirect_uri
    from auth_kit.social.utils import get_social_login_callback_url
    return get_social_login_callback_url(request, view, social_app)


def get_contest_and_request_related_start_and_end_date(request, contest):
    contest_start_date = contest.start_date
    contest_end_date = contest.end_date
    limit = int(request.query_params.get("limit", 0))
    end_date = min(datetime.today().date() + timedelta(days=1), request.query_params.get("end_date", contest_end_date))
    if limit > 0:
        start_date = max(end_date - timedelta(days=limit), contest_start_date)
    else:
        start_date = max(request.query_params.get("start_date", contest_start_date), contest_start_date)
    return start_date, end_date