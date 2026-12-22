"""
The read-only analytics tools the assistant can call, wrapping admin_panel.stats_service.
The contest is passed by the service, never by the model, which only sets the arguments declared in the tool schema:
they are cast and clamped here, failures become a short error for the model and results are capped in size.
"""
import json
import logging
from dataclasses import dataclass
from typing import Callable

from admin_panel import stats_service
from core import util_methods

logger = logging.getLogger(__name__)

MAX_TOOL_RESULT_CHARS = 6000
DEFAULT_MEMBERS_PAGE_SIZE = 10
MAX_MEMBERS_PAGE_SIZE = 20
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


def _list_members(contest, **arguments):
    """A page of members without the ids that the model does not need, to keep it small"""
    page = stats_service.members_stats(contest, **{"page_size": DEFAULT_MEMBERS_PAGE_SIZE, **arguments})
    for row in page["results"]:
        row.pop("person_id", None)
        row["groups"] = [group["name"] for group in row["groups"]]
    return page


TOOLS = {tool.name: tool for tool in [
    Tool("get_contest_overview",
         "Contest-wide numbers for a period: members by role, active members, submissions, points and a per day "
         "series.",
         DATE_PROPERTIES, stats_service.contest_overview),
    Tool("list_members",
         "Participants with their points, rank (equal points share a rank), submissions, active days, last "
         "submission date, country and groups. Paginated and sorted by points, highest first, unless `ordering` says "
         "otherwise: use it to search a member by name or to get the top or bottom members.",
         {"search": {"type": "string", "description": "Words to look for in the username, first name or last name."},
          "ordering": {"type": "string", "enum": [prefix + name for name in stats_service.MEMBER_ORDERINGS
                                                  for prefix in ("", "-")],
                       "description": "Sort order, a leading - means descending. Defaults to -total_points."},
          "group_id": {"type": "string",
                       "description": "Only the members of this group (an id from get_groups_stats)."},
          "page": {"type": "integer", "minimum": 1, "description": "Page number, starting at 1."},
          "page_size": {"type": "integer", "minimum": 1, "maximum": MAX_MEMBERS_PAGE_SIZE,
                        "description": f"Members per page, {DEFAULT_MEMBERS_PAGE_SIZE} by default, at most "
                                       f"{MAX_MEMBERS_PAGE_SIZE}. Use a small value to get only the top or bottom "
                                       "members."},
          **DATE_PROPERTIES},
         _list_members),
    Tool("get_member_detail",
         "Points per criterion and per day of one participant, plus their rank and groups.",
         {"member_id": {"type": "string",
                        "description": "The member's id, as returned in the `id` field of list_members."},
          **DATE_PROPERTIES},
         stats_service.member_detail_stats, required=("member_id",)),
    Tool("get_criteria_stats",
         "Per criterion: submissions, how many participants did it, completion rate (share of participants) and "
         "points.",
         DATE_PROPERTIES, stats_service.criteria_stats),
    Tool("get_groups_stats",
         "Per group: id, members count, total and average points, submissions and rank.",
         DATE_PROPERTIES, stats_service.groups_stats),
    Tool("get_countries_stats",
         "Participants and points per country (ISO 3166-1 alpha-2 code, null when unknown).",
         DATE_PROPERTIES, stats_service.countries_stats),
]}


def declarations():
    return [tool.declaration() for tool in TOOLS.values()]


def _clean_arguments(tool, arguments):
    """Keeps only the arguments declared by the tool (so a contest_id is dropped), cast and clamped to their schema"""
    cleaned = {}
    for name, value in arguments.items():
        schema = tool.properties.get(name)
        if schema is None or value in (None, ""):
            continue
        if schema["type"] == "integer":
            value = util_methods.to_int(value)
            if value is None:
                raise ToolError(f"{name} must be an integer")
            value = min(max(value, schema.get("minimum", value)), schema.get("maximum", float("inf")))
        else:
            value = str(value).strip()[:MAX_ARG_CHARS]
            if "enum" in schema and value not in schema["enum"]:
                raise ToolError(f"{name} must be one of: {', '.join(schema['enum'])}")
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
    arguments = arguments if isinstance(arguments, dict) else {}
    trace = {"name": name, "args": {str(k): str(v)[:MAX_ARG_CHARS] for k, v in arguments.items()}, "ok": False}
    tool = TOOLS.get(name)
    if tool is None:
        return {"error": f"Unknown tool '{name}'. Available tools: {', '.join(TOOLS)}."}, trace
    try:
        response = {"result": _capped(tool.run(contest, **_clean_arguments(tool, arguments)))}
        trace["ok"] = True
    except (ToolError, stats_service.StatsValueError, stats_service.StatsNotFound) as error:
        response = {"error": str(error)}
    except Exception:
        logger.exception("AI tool %s failed", name)
        response = {"error": "The tool failed unexpectedly."}
    return response, trace
