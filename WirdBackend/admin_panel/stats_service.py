"""
Contest statistics for the admin dashboard and the AI tools: JSON friendly dicts, aggregated in the database.
Invalid input raises StatsValueError, an unknown member or group StatsNotFound and a member outside the scope
StatsForbidden, the callers translate them.

The functions see the whole contest by default. A caller that must show less (the views for a plain admin) passes
`scope_groups`, a Group queryset: only the people of those groups and those groups are then reported, while the
ranks stay the contest-wide ones so that they do not change with who is looking.
"""
import uuid
from bisect import bisect_right
from datetime import datetime, timedelta

from django.db.models import Count, F, Max, Q, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone
from django.utils.translation import gettext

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


class StatsValueError(ValueError):
    """The caller asked for something invalid (bad date, ordering, page size...)."""


class StatsNotFound(LookupError):
    """The requested member/group does not exist in this contest."""


class StatsForbidden(PermissionError):
    """The requested member exists but is not in the scope_groups of the caller."""


def _parse_date(value, name):
    if value in (None, ""):
        return None
    try:
        return datetime.strptime(str(value), "%Y-%m-%d").date()
    except ValueError:
        raise StatsValueError(gettext("%(name)s must be a valid date in the format YYYY-MM-DD") % {"name": name})


def resolve_date_range(contest, start_date=None, end_date=None):
    """The inclusive (start, end) to report on: by default contest.start_date .. min(contest.end_date, today),
    the latest MAX_RANGE_DAYS days of it when that is longer."""
    start, end = _parse_date(start_date, "start_date"), _parse_date(end_date, "end_date")
    if end is None:
        end = min(contest.end_date, timezone.localdate())
    if start is None:
        start = max(min(contest.start_date, end), end - timedelta(days=MAX_RANGE_DAYS - 1))
    if end < start:
        raise StatsValueError(gettext("end_date must not be before start_date"))
    if (end - start).days + 1 > MAX_RANGE_DAYS:
        raise StatsValueError(
            gettext("the date range must not be longer than %(days)d days") % {"days": MAX_RANGE_DAYS})
    return start, end


def _dates(start, end):
    # get_dates_between_two_dates excludes the end date
    return util_methods.get_dates_between_two_dates(start, end + timedelta(days=1))


def _range_json(start, end):
    return {"start_date": start.isoformat(), "end_date": end.isoformat()}


def _round(numerator, denominator, digits=2):
    return round(numerator / denominator, digits) if denominator else 0.0


def _row(rows, key, *fields):
    """The `fields` of the aggregated row of `key`, zeros when there is none"""
    row = rows.get(key)
    return {field: row[field] if row else 0 for field in fields}


def _participants(contest):
    return ContestPerson.objects.filter(contest=contest, contest_role=MEMBER)


def _groups(contest, scope_groups=None):
    groups = Group.objects.filter(contest=contest)
    return groups if scope_groups is None else groups.filter(id__in=scope_groups)


def _people_of(scope_groups):
    """Ids of everybody enrolled in the groups, whatever their role in the group"""
    return ContestPersonGroup.objects.filter(group__in=scope_groups).values("contest_person_id")


def _participant_records(contest, start, end):
    """Point records (submissions) of the contest participants inside the date range"""
    return PointRecord.objects.filter(person__contest=contest, person__contest_role=MEMBER,
                                      record_date__range=(start, end))


def contest_overview(contest, start_date=None, end_date=None):
    start, end = resolve_date_range(contest, start_date, end_date)
    by_role = list(ContestPerson.objects.filter(contest=contest).values("contest_role")
                   .annotate(count=Count("id")).order_by("contest_role"))
    role_counts = {row["contest_role"]: row["count"] for row in by_role}
    total_participants = role_counts.get(MEMBER, 0)

    last_7_days = Q(record_date__gte=end - timedelta(days=6))
    last_30_days = Q(record_date__gte=end - timedelta(days=29))
    records = _participant_records(contest, start, end)
    totals = records.aggregate(
        submissions=Count("id"), points=Coalesce(Sum("point_total"), 0),
        submissions_last_7_days=Count("id", filter=last_7_days),
        active_last_7_days=Count("person_id", distinct=True, filter=last_7_days),
        active_last_30_days=Count("person_id", distinct=True, filter=last_30_days))
    per_day = {row["record_date"]: row for row in records.values("record_date").annotate(
        submissions=Count("id"), points=Sum("point_total"), active_members=Count("person_id", distinct=True))}
    daily = [{"date": day.isoformat(), **_row(per_day, day, "submissions", "points", "active_members")}
             for day in _dates(start, end)]
    return {
        "range": _range_json(start, end),
        "members": {"total_participants": total_participants,
                    "by_role": [{"role": row["contest_role"], "count": row["count"]} for row in by_role],
                    "pending": role_counts.get(ContestPerson.ContestRole.PENDING_MEMBER, 0),
                    "active_last_7_days": totals["active_last_7_days"],
                    "active_last_30_days": totals["active_last_30_days"]},
        "submissions": {"total": totals["submissions"], "last_7_days": totals["submissions_last_7_days"]},
        "points": {"total": totals["points"],
                   "average_per_participant": _round(totals["points"], total_participants)},
        "daily": daily,
    }


def _member_annotations(start, end):
    in_range = Q(contest_person_points__record_date__range=(start, end))
    return dict(
        total_points=Coalesce(Sum("contest_person_points__point_total", filter=in_range), 0),
        submissions_count=Count("contest_person_points", filter=in_range),
        active_days=Count("contest_person_points__record_date", filter=in_range, distinct=True),
        last_submission_date=Max("contest_person_points__record_date", filter=in_range))


def _ranks(contest, start, end, totals):
    """Maps every positive total to its rank: 1 + the number of participants with strictly more points"""
    totals = {total for total in totals if total > 0}
    if not totals:
        return {}
    higher = sorted(models_helper.get_leaderboard(contest, start, end).filter(total_points__gte=min(totals))
                    .values_list("total_points", flat=True))
    return {total: 1 + len(higher) - bisect_right(higher, total) for total in totals}


def _member_json(contest_person, groups, ranks):
    person = contest_person.person
    return {
        "id": str(contest_person.id), "person_id": str(person.id), "username": person.username,
        "first_name": person.first_name, "last_name": person.last_name, "country": person.country or None,
        "role": contest_person.contest_role, "total_points": contest_person.total_points,
        "rank": ranks.get(contest_person.total_points), "submissions_count": contest_person.submissions_count,
        "active_days": contest_person.active_days,
        "last_submission_date": (contest_person.last_submission_date.isoformat()
                                 if contest_person.last_submission_date else None),
        "groups": groups.get(contest_person.id, []),
    }


def _groups_of(contest_person_ids, scope_groups=None):
    memberships = (ContestPersonGroup.objects
                   .filter(contest_person_id__in=contest_person_ids, group_role=GROUP_MEMBER)
                   .filter(**({} if scope_groups is None else {"group__in": scope_groups}))
                   .values("contest_person_id", "group_id", "group__name").order_by("group__name", "group_id"))
    groups = {}
    for membership in memberships:
        groups.setdefault(membership["contest_person_id"], []).append(
            {"id": str(membership["group_id"]), "name": membership["group__name"]})
    return groups


def _positive_int(value, name, default, maximum=None):
    if value in (None, ""):
        return default
    try:
        return util_methods.parse_positive_int(value, maximum)
    except (TypeError, ValueError):
        limit = gettext("between 1 and %(maximum)d") % {"maximum": maximum} if maximum else gettext("at least 1")
        raise StatsValueError(gettext("%(name)s must be %(limit)s") % {"name": name, "limit": limit})


def _parse_uuid(value, what):
    try:
        return uuid.UUID(str(value))
    except ValueError:
        raise StatsNotFound(gettext("%(what)s not found") % {"what": what})


def _member_ordering(ordering):
    descending = (ordering or "-total_points").startswith("-")
    name = (ordering or "-total_points").removeprefix("-")
    if name not in MEMBER_ORDERINGS:
        raise StatsValueError(gettext("ordering must be one of: %(choices)s") % {
            "choices": ", ".join(MEMBER_ORDERINGS + tuple("-" + o for o in MEMBER_ORDERINGS))})
    if name == "last_submission_date":
        # members who never submitted come last in both directions
        return [F(name).desc(nulls_last=True) if descending else F(name).asc(nulls_last=True), "id"]
    name = "person__username" if name == "username" else name
    return [("-" if descending else "") + name, "person__username", "id"]


def members_stats(contest, start_date=None, end_date=None, search=None, ordering=None, group_id=None, page=None,
                  page_size=None, scope_groups=None):
    start, end = resolve_date_range(contest, start_date, end_date)
    order_by = _member_ordering(ordering)
    page = _positive_int(page, "page", 1)
    page_size = _positive_int(page_size, "page_size", DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE)

    participants = _participants(contest).select_related("person")
    if scope_groups is not None:
        participants = participants.filter(id__in=_people_of(scope_groups))
    if group_id not in (None, ""):
        group_id = _parse_uuid(group_id, gettext("group"))
        if not _groups(contest, scope_groups).filter(id=group_id).exists():
            raise StatsNotFound(gettext("group not found"))
        group_members = ContestPersonGroup.objects.filter(group_id=group_id, group_role=GROUP_MEMBER)
        participants = participants.filter(id__in=group_members.values("contest_person_id"))
    # same semantics as DRF's SearchFilter: every term has to match one of the name fields
    for term in (search or "").split():
        participants = participants.filter(Q(person__username__icontains=term) | Q(person__first_name__icontains=term)
                                          | Q(person__last_name__icontains=term))

    count = participants.count()
    offset = (page - 1) * page_size
    rows = list(participants.annotate(**_member_annotations(start, end)).order_by(*order_by)[offset:offset + page_size])
    ranks = _ranks(contest, start, end, [row.total_points for row in rows])
    groups = _groups_of([row.id for row in rows], scope_groups)
    return {"count": count, "page": page, "page_size": page_size,
            "results": [_member_json(row, groups, ranks) for row in rows]}


def _criteria_info(contest):
    """Criteria of the contest in display order (section, then position inside the section)"""
    return (ContestCriterion.objects.filter(contest=contest).select_related("section")
            .order_by("section__position", "section__label", "order_in_section", "label"))


def member_detail_stats(contest, member_id=None, start_date=None, end_date=None, scope_groups=None):
    start, end = resolve_date_range(contest, start_date, end_date)
    member_id = _parse_uuid(member_id, gettext("member"))
    if scope_groups is not None and not _people_of(scope_groups).filter(contest_person_id=member_id).exists():
        raise StatsForbidden(gettext("this member is not in your groups"))
    member = (ContestPerson.objects.filter(contest=contest, id=member_id)
              .select_related("person").annotate(**_member_annotations(start, end)).first())
    if member is None:
        raise StatsNotFound(gettext("member not found"))
    ranks = _ranks(contest, start, end, [member.total_points]) if member.contest_role == MEMBER else {}

    records = PointRecord.objects.filter(person=member, record_date__range=(start, end))
    per_criterion = {row["contest_criterion_id"]: row for row in records.values("contest_criterion_id").annotate(
        submissions=Count("id"), total_points=Sum("point_total"))}
    per_day = {row["record_date"]: row for row in records.values("record_date").annotate(
        submissions=Count("id"), points=Sum("point_total"))}
    return {
        "member": _member_json(member, _groups_of([member.id], scope_groups), ranks),
        "per_criterion": [{
            "criterion_id": str(criterion.id), "label": criterion.label, "section_label": criterion.section.label,
            "resourcetype": type(criterion).__name__,
            **_row(per_criterion, criterion.id, "submissions", "total_points"),
            "max_points": criterion.maximum_possible_points} for criterion in _criteria_info(contest)],
        "daily": [{"date": day.isoformat(), **_row(per_day, day, "points", "submissions")}
                  for day in _dates(start, end)],
    }


def criteria_stats(contest, start_date=None, end_date=None):
    start, end = resolve_date_range(contest, start_date, end_date)
    total_participants = _participants(contest).count()
    stats = {row["contest_criterion_id"]: row for row in _participant_records(contest, start, end)
             .values("contest_criterion_id").annotate(submissions=Count("id"), points=Sum("point_total"),
                                                      participants=Count("person_id", distinct=True))}
    result = []
    for criterion in _criteria_info(contest):
        row = _row(stats, criterion.id, "submissions", "participants", "points")
        result.append({
            "id": str(criterion.id), "label": criterion.label, "section_id": str(criterion.section_id),
            "section_label": criterion.section.label, "resourcetype": type(criterion).__name__,
            "max_points": criterion.maximum_possible_points, "submissions_count": row["submissions"],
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
    groups = list(Group.objects.filter(contest=contest).annotate(
        participants_count=Count("contestpersongroup__contest_person", distinct=True, filter=member_of_group),
        total_points=Coalesce(Sum(points + "__point_total", filter=in_range), 0),
        submissions_count=Count(points, filter=in_range)).order_by("-total_points", "name", "id"))
    result = []
    for position, group in enumerate(groups, start=1):
        # groups with the same points share a rank
        tied = result and result[-1]["total_points"] == group.total_points
        result.append({"id": str(group.id), "name": group.name, "members_count": group.participants_count,
                       "total_points": group.total_points,
                       "average_points_per_member": _round(group.total_points, group.participants_count),
                       "submissions_count": group.submissions_count,
                       "rank": result[-1]["rank"] if tied else position})
    # the ranks above are among all the groups, the same whoever looks
    if scope_groups is not None:
        visible = {str(pk) for pk in _groups(contest, scope_groups).values_list("id", flat=True)}
        result = [row for row in result if row["id"] in visible]
    return result


def countries_stats(contest, start_date=None, end_date=None):
    start, end = resolve_date_range(contest, start_date, end_date)
    in_range = Q(contest_person_points__record_date__range=(start, end))
    rows = (_participants(contest).values("person__country")
            .annotate(members_count=Count("id", distinct=True),
                      total_points=Coalesce(Sum("contest_person_points__point_total", filter=in_range), 0)))
    merged = {}  # blank and null countries are both "unknown"
    for row in rows:
        entry = merged.setdefault(row["person__country"] or None, {"members_count": 0, "total_points": 0})
        entry["members_count"] += row["members_count"]
        entry["total_points"] += row["total_points"]
    return [{"country": country, **entry}
            for country, entry in sorted(merged.items(), key=lambda item: (-item[1]["members_count"], item[0] is None,
                                                                         item[0] or ""))]
