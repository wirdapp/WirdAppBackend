"""
The read-only analytics tools the assistant can call. They wrap admin_panel.stats_service (and the leaderboard helper).

The contest is passed by the service, never by the model: a tool only receives the arguments declared in its schema, so
the model can neither choose nor see another contest. Arguments are validated and clamped here, failures are turned into
a short error for the model instead of an exception, and results are capped in size before they go back to the model.
"""
import json
import logging
from dataclasses import dataclass
from typing import Callable

from django.utils.translation import gettext

from admin_panel import stats_service
from core import models_helper

logger = logging.getLogger(__name__)

MAX_TOOL_RESULT_CHARS = 12000
MAX_MEMBERS_PAGE_SIZE = 50
MAX_LEADERBOARD_SIZE = 20
MAX_ARG_CHARS = 100


class ToolError(Exception):
    """A bad tool argument, its message is shown to the model"""


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    properties: dict  # JSON schema of the arguments, also used to validate and clamp them
    run: Callable  # run(contest, **arguments) -> JSON serialisable data
    required: tuple = ()

    def declaration(self):
        parameters = {"type": "object", "properties": self.properties}
        if self.required:  # an empty `required` list is not valid in every JSON schema dialect
            parameters["required"] = list(self.required)
        return {"name": self.name, "description": self.description, "parameters": parameters}


def _date_property(what):
    return {"type": "string", "description": f"{what} as YYYY-MM-DD. Optional."}


DATE_PROPERTIES = {
    "start_date": _date_property("First day of the period to report on"),
    "end_date": _date_property("Last day (inclusive) of the period to report on"),
}


def _leaderboard(contest, limit=10, start_date=None, end_date=None):
    start, end = stats_service.resolve_date_range(contest, start_date, end_date)
    ranking = models_helper.get_leaderboard(contest, start, end).select_related("person").order_by(
        "-total_points", "person__username")
    rows = []
    for position, member in enumerate(ranking[:limit], start=1):
        tied = rows and rows[-1]["total_points"] == member.total_points  # same points share the rank
        person = member.person
        rows.append({"rank": rows[-1]["rank"] if tied else position, "member_id": str(member.id),
                     "username": person.username, "first_name": person.first_name, "last_name": person.last_name,
                     "country": person.country or None, "total_points": member.total_points})
    return {"range": {"start_date": start.isoformat(), "end_date": end.isoformat()},
            "participants_with_points": ranking.count(), "results": rows}


def _list_members(contest, group_id=None, **arguments):
    return stats_service.members_stats(contest, group=group_id, **arguments)


def _member_detail(contest, member_id=None, **dates):
    return stats_service.member_detail_stats(contest, member_id, **dates)


TOOLS = {tool.name: tool for tool in [
    Tool("get_contest_overview",
         "Contest-wide numbers for a period: members by role, active members, submissions, points and a per day series.",
         DATE_PROPERTIES, stats_service.contest_overview),
    Tool("list_members",
         "Participants with their points, rank, submissions, active days, last submission date, country and groups. "
         "Paginated, use it to search a member by name or to list the top or bottom members.",
         {"search": {"type": "string", "description": "Words to look for in the username, first name or last name."},
          "ordering": {"type": "string", "enum": [prefix + name for name in stats_service.MEMBER_ORDERINGS
                                                  for prefix in ("", "-")],
                       "description": "Sort order, a leading - means descending. Defaults to -total_points."},
          "group_id": {"type": "string", "description": "Only the members of this group (an id from get_groups_stats)."},
          "page": {"type": "integer", "minimum": 1, "description": "Page number, starting at 1."},
          "page_size": {"type": "integer", "minimum": 1, "maximum": MAX_MEMBERS_PAGE_SIZE,
                        "description": f"Members per page, at most {MAX_MEMBERS_PAGE_SIZE}."},
          **DATE_PROPERTIES},
         _list_members),
    Tool("get_member_detail",
         "Points per criterion and per day of one participant, plus their rank and groups.",
         {"member_id": {"type": "string", "description": "The member's id, as returned in the `id` field of list_members."},
          **DATE_PROPERTIES},
         _member_detail, required=("member_id",)),
    Tool("get_criteria_stats",
         "Per criterion: submissions, how many participants did it, completion rate (share of participants) and points.",
         DATE_PROPERTIES, stats_service.criteria_stats),
    Tool("get_groups_stats",
         "Per group: id, members count, total and average points, submissions and rank.",
         DATE_PROPERTIES, stats_service.groups_stats),
    Tool("get_countries_stats",
         "Participants and points per country (ISO 3166-1 alpha-2 code, null when unknown).",
         DATE_PROPERTIES, stats_service.countries_stats),
    Tool("get_leaderboard",
         f"The top participants by points (ties share a rank), at most {MAX_LEADERBOARD_SIZE}.",
         {"limit": {"type": "integer", "minimum": 1, "maximum": MAX_LEADERBOARD_SIZE,
                    "description": f"How many participants to return, at most {MAX_LEADERBOARD_SIZE}. Defaults to 10."},
          **DATE_PROPERTIES},
         _leaderboard),
]}


def declarations():
    return [tool.declaration() for tool in TOOLS.values()]


def _clean_arguments(tool, arguments):
    """Keeps only the arguments declared by the tool (so a contest_id is dropped), cast and clamped to their schema"""
    cleaned = {}
    for name, value in (arguments if isinstance(arguments, dict) else {}).items():
        schema = tool.properties.get(name)
        if schema is None or value in (None, ""):
            continue
        if schema["type"] == "integer":
            try:
                value = int(float(value))
            except (TypeError, ValueError, OverflowError):  # OverflowError: float('inf')
                raise ToolError(gettext("%(name)s must be an integer") % {"name": name})
            value = min(max(value, schema.get("minimum", value)), schema.get("maximum", float("inf")))
        else:
            value = str(value).strip()[:MAX_ARG_CHARS]
            if "enum" in schema and value not in schema["enum"]:
                raise ToolError(gettext("%(name)s must be one of: %(choices)s") % {
                    "name": name, "choices": ", ".join(schema["enum"])})
        cleaned[name] = value
    return cleaned


def _capped(data):
    text = json.dumps(data, ensure_ascii=False, default=str)
    if len(text) <= MAX_TOOL_RESULT_CHARS:
        return data
    return {"truncated": True, "note": "The result was too long and is cut, ask for a shorter period or fewer items.",
            "partial_json": text[:MAX_TOOL_RESULT_CHARS]}


def execute_tool(contest, name, arguments):
    """
    Runs a tool call of the model on the contest. Returns (response, trace): `response` is the dict sent back to the
    model ({"result": ...} or {"error": "..."}) and `trace` the compact record kept with the message.
    """
    tool = TOOLS.get(name)
    if tool is None:
        trace = {"name": name, "args": {}, "ok": False}
        return {"error": f"Unknown tool '{name}'. Available tools: {', '.join(TOOLS)}."}, trace
    try:
        cleaned = _clean_arguments(tool, arguments)
    except ToolError as error:
        raw = arguments if isinstance(arguments, dict) else {}
        return {"error": str(error)}, {"name": name, "args": {str(k): str(v)[:MAX_ARG_CHARS] for k, v in raw.items()},
                                       "ok": False}
    trace = {"name": name, "args": cleaned, "ok": True}
    try:
        return {"result": _capped(tool.run(contest, **cleaned))}, trace
    except (stats_service.StatsValueError, stats_service.StatsNotFound) as error:
        response = {"error": str(error)}
    except Exception:
        logger.exception("AI tool %s failed", name)
        response = {"error": "The tool failed unexpectedly."}
    trace["ok"] = False
    return response, trace
