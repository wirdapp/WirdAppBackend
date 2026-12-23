"""
Contest statistics for the Insights page and the AI tools: JSON friendly dicts, aggregated in the database.
Invalid input and unknown members or groups raise the DRF/Django exceptions (APIException, Http404).

The functions see the whole contest by default. A caller that must show less (the views for a plain admin) passes
`scope_groups`, a Group queryset of the contest: only those groups and their people are then reported, while the ranks
stay the contest-wide ones so that they do not change with who is looking.
"""
from datetime import date, timedelta

from django.db.models import Count, F, Max, Prefetch, Q, Sum, Window
from django.db.models.functions import Coalesce, Rank
from django.utils import timezone
from django.utils.translation import gettext
from rest_framework.exceptions import ParseError
from rest_framework.generics import get_object_or_404

from admin_panel.models import ContestCriterion, ContestPersonGroup, Group
from core import models_helper, util_methods
from core.models import ContestPerson
from member_panel.models import PointRecord

MAX_RANGE_DAYS = 366
DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 100
MEMBER_ORDERINGS = ("total_points", "username", "submissions_count", "last_submission_date")
MEMBER = ContestPerson.ContestRole.MEMBER
GROUP_MEMBER = ContestPersonGroup.GroupRole.MEMBER


def resolve_date_range(contest, start_date=None, end_date=None):
    """The inclusive (start, end) to report on: by default contest.start_date .. min(contest.end_date, today),
    the latest MAX_RANGE_DAYS days of it when that is longer."""
    try:
        start = date.fromisoformat(str(start_date)) if start_date else None
        end = date.fromisoformat(str(end_date)) if end_date else min(contest.end_date, timezone.localdate())
    except ValueError:
        raise ParseError(gettext("dates must be valid and in the format YYYY-MM-DD"))
    if start is None:
        start = max(min(contest.start_date, end), end - timedelta(days=MAX_RANGE_DAYS - 1))
    if not 0 <= (end - start).days < MAX_RANGE_DAYS:
        raise ParseError(gettext("end_date must be on or after start_date and at most %(days)d days long")
                         % {"days": MAX_RANGE_DAYS})
    return start, end


def _dates(start, end):
    # get_dates_between_two_dates excludes the end date
    return util_methods.get_dates_between_two_dates(start, end + timedelta(days=1))


def _round(numerator, denominator, digits=2):
    return round(numerator / denominator, digits) if denominator else 0.0


def _row(rows, key, *fields):
    """The `fields` of the aggregated row of `key`, zeros when there is none"""
    row = rows.get(key)
    return {field: row[field] if row else 0 for field in fields}


def _people(contest_persons, scope_groups):
    """`contest_persons` limited to those enrolled in the scope_groups, whatever their role in the group"""
    if scope_groups is None:
        return contest_persons
    return contest_persons.filter(id__in=ContestPersonGroup.objects.filter(group__in=scope_groups)
                                  .values("contest_person_id"))


def _participants(contest, scope_groups):
    return _people(ContestPerson.objects.filter(contest=contest, contest_role=MEMBER), scope_groups)


def _participant_records(contest, start, end, scope_groups):
    """Point records (submissions) of the participants inside the date range"""
    return PointRecord.objects.filter(person__in=_participants(contest, scope_groups), record_date__range=(start, end))


def contest_overview(contest, start_date=None, end_date=None, scope_groups=None):
    start, end = resolve_date_range(contest, start_date, end_date)
    people = _people(ContestPerson.objects.filter(contest=contest), scope_groups)
    by_role = list(people.values(role=F("contest_role")).annotate(count=Count("id")).order_by("role"))
    role_counts = {row["role"]: row["count"] for row in by_role}
    total_participants = role_counts.get(MEMBER, 0)

    records = _participant_records(contest, start, end, scope_groups)
    totals = records.aggregate(
        submissions=Count("id"), points=Coalesce(Sum("point_total"), 0),
        active_last_7_days=Count("person_id", distinct=True, filter=Q(record_date__gte=end - timedelta(days=6))),
        active_last_30_days=Count("person_id", distinct=True, filter=Q(record_date__gte=end - timedelta(days=29))))
    per_day = {row["record_date"]: row for row in records.values("record_date").annotate(
        submissions=Count("id"), points=Sum("point_total"), active_members=Count("person_id", distinct=True))}
    return {
        "range": {"start_date": start.isoformat(), "end_date": end.isoformat()},
        "members": {"total_participants": total_participants, "by_role": by_role,
                    "pending": role_counts.get(ContestPerson.ContestRole.PENDING_MEMBER, 0),
                    "active_last_7_days": totals["active_last_7_days"],
                    "active_last_30_days": totals["active_last_30_days"]},
        "submissions": {"total": totals["submissions"]},
        "points": {"total": totals["points"],
                   "average_per_participant": _round(totals["points"], total_participants)},
        "daily": [{"date": day.isoformat(), **_row(per_day, day, "submissions", "points", "active_members")}
                  for day in _dates(start, end)],
    }


def _with_stats(contest_persons, start, end, scope_groups):
    """Annotates and prefetches what _member_json reports"""
    in_range = Q(contest_person_points__record_date__range=(start, end))
    memberships = (ContestPersonGroup.objects.filter(group_role=GROUP_MEMBER).select_related("group")
                   .order_by("group__name", "group_id"))
    if scope_groups is not None:
        memberships = memberships.filter(group__in=scope_groups)
    return (contest_persons.select_related("person")
            .prefetch_related(Prefetch("contestpersongroup_set", memberships, to_attr="memberships"))
            .annotate(
                total_points=Coalesce(Sum("contest_person_points__point_total", filter=in_range), 0),
                submissions_count=Count("contest_person_points", filter=in_range),
                active_days=Count("contest_person_points__record_date", filter=in_range, distinct=True),
                last_submission_date=Max("contest_person_points__record_date", filter=in_range)))


def _ranks(contest, start, end):
    """ContestPerson id -> rank among the participants (ties share it), none for those without points"""
    leaderboard = models_helper.get_leaderboard(contest, start, end)
    return dict(leaderboard.annotate(rank=Window(Rank(), order_by=F("total_points").desc()))
                .values_list("id", "rank"))


def _member_json(contest_person, ranks):
    person = contest_person.person
    last_submission = contest_person.last_submission_date
    return {
        "id": str(contest_person.id), "username": person.username,
        "first_name": person.first_name, "last_name": person.last_name, "country": person.country,
        "total_points": contest_person.total_points, "rank": ranks.get(contest_person.id),
        "submissions_count": contest_person.submissions_count, "active_days": contest_person.active_days,
        "last_submission_date": last_submission and last_submission.isoformat(),
        "groups": [{"id": str(m.group_id), "name": m.group.name} for m in contest_person.memberships],
    }


def members_stats(contest, start_date=None, end_date=None, search=None, ordering=None, group_id=None, page=None,
                  page_size=None, scope_groups=None):
    start, end = resolve_date_range(contest, start_date, end_date)
    ordering = ordering or "-total_points"
    field = ordering.removeprefix("-")
    if field not in MEMBER_ORDERINGS:
        raise ParseError(gettext("ordering must be one of: %(choices)s") % {"choices": ", ".join(MEMBER_ORDERINGS)})
    key = F("person__username" if field == "username" else field)
    # members who never submitted come last in both directions of last_submission_date
    key = key.desc(nulls_last=True) if ordering.startswith("-") else key.asc(nulls_last=True)
    try:
        page, page_size = int(page or 1), min(int(page_size or DEFAULT_PAGE_SIZE), MAX_PAGE_SIZE)
    except ValueError:
        page = 0
    if page < 1 or page_size < 1:
        raise ParseError(gettext("page and page_size must be positive integers"))

    participants = _participants(contest, scope_groups)
    if group_id:
        groups = Group.objects.filter(contest=contest) if scope_groups is None else scope_groups
        group = get_object_or_404(groups, id=group_id)
        participants = participants.filter(id__in=ContestPersonGroup.objects.filter(
            group=group, group_role=GROUP_MEMBER).values("contest_person_id"))
    # same semantics as DRF's SearchFilter: every term has to match one of the name fields
    for term in (search or "").split():
        participants = participants.filter(Q(person__username__icontains=term) | Q(person__first_name__icontains=term)
                                          | Q(person__last_name__icontains=term))

    offset = (page - 1) * page_size
    ordered = _with_stats(participants, start, end, scope_groups).order_by(key, "person__username", "id")
    ranks = _ranks(contest, start, end)
    return {"count": participants.count(),
            "results": [_member_json(row, ranks) for row in ordered[offset:offset + page_size]]}


def _criteria(contest):
    """Criteria of the contest in display order (section, then position inside the section)"""
    return (ContestCriterion.objects.filter(contest=contest).select_related("section")
            .order_by("section__position", "section__label", "order_in_section", "label"))


def member_detail_stats(contest, member_id, start_date=None, end_date=None, scope_groups=None):
    start, end = resolve_date_range(contest, start_date, end_date)
    members = _people(ContestPerson.objects.filter(contest=contest), scope_groups)
    member = get_object_or_404(_with_stats(members, start, end, scope_groups), id=member_id)

    records = PointRecord.objects.filter(person=member, record_date__range=(start, end))
    per_criterion = {row["contest_criterion_id"]: row for row in records.values("contest_criterion_id").annotate(
        submissions=Count("id"), total_points=Sum("point_total"))}
    per_day = {row["record_date"]: row for row in records.values("record_date").annotate(
        submissions=Count("id"), points=Sum("point_total"))}
    return {
        "member": _member_json(member, _ranks(contest, start, end)),
        "per_criterion": [{
            "criterion_id": str(criterion.id), "label": criterion.label, "section_label": criterion.section.label,
            **_row(per_criterion, criterion.id, "submissions", "total_points"),
            "max_points": criterion.maximum_possible_points} for criterion in _criteria(contest)],
        "daily": [{"date": day.isoformat(), **_row(per_day, day, "points", "submissions")}
                  for day in _dates(start, end)],
    }


def criteria_stats(contest, start_date=None, end_date=None, scope_groups=None):
    start, end = resolve_date_range(contest, start_date, end_date)
    total_participants = _participants(contest, scope_groups).count()
    stats = {row["contest_criterion_id"]: row for row in _participant_records(contest, start, end, scope_groups)
             .values("contest_criterion_id").annotate(submissions=Count("id"), points=Sum("point_total"),
                                                      participants=Count("person_id", distinct=True))}
    result = []
    for criterion in _criteria(contest):
        row = _row(stats, criterion.id, "submissions", "participants", "points")
        result.append({
            "id": str(criterion.id), "label": criterion.label, "section_id": str(criterion.section_id),
            "section_label": criterion.section.label, "submissions_count": row["submissions"],
            "participants_count": row["participants"],
            "completion_rate": _round(row["participants"], total_participants, 4),
            "total_points": row["points"],
            "average_points_per_submission": _round(row["points"], row["submissions"])})
    return result


def groups_stats(contest, start_date=None, end_date=None, scope_groups=None):
    start, end = resolve_date_range(contest, start_date, end_date)
    # only participants in the group as members count, like models_helper.get_group_leaderboard
    member_of_group = Q(contestpersongroup__group_role=GROUP_MEMBER,
                        contestpersongroup__contest_person__contest_role=MEMBER)
    points = "contestpersongroup__contest_person__contest_person_points"
    in_range = member_of_group & Q(**{points + "__record_date__range": (start, end)})
    groups = (Group.objects.filter(contest=contest).annotate(
        participants_count=Count("contestpersongroup__contest_person", distinct=True, filter=member_of_group),
        total_points=Coalesce(Sum(points + "__point_total", filter=in_range), 0),
        submissions_count=Count(points, filter=in_range))
        .annotate(rank=Window(Rank(), order_by=F("total_points").desc())).order_by("rank", "name", "id"))
    # filtered after the query: the ranks are among all the groups of the contest
    visible = None if scope_groups is None else set(scope_groups.values_list("id", flat=True))
    return [{"id": str(group.id), "name": group.name, "members_count": group.participants_count,
             "total_points": group.total_points,
             "average_points_per_member": _round(group.total_points, group.participants_count),
             "submissions_count": group.submissions_count, "rank": group.rank}
            for group in groups if visible is None or group.id in visible]


def countries_stats(contest, start_date=None, end_date=None, scope_groups=None):
    start, end = resolve_date_range(contest, start_date, end_date)
    in_range = Q(contest_person_points__record_date__range=(start, end))
    return list(_participants(contest, scope_groups).values(country=F("person__country"))
                .annotate(members_count=Count("id", distinct=True),
                          total_points=Coalesce(Sum("contest_person_points__point_total", filter=in_range), 0))
                .order_by("-members_count", F("country").asc(nulls_last=True)))
