"""
The tools the assistant can call: read-only analytics wrapping admin_panel.stats_service, a listing of the sections and
criteria, and `propose_criteria`, which only dry-runs a proposal and keeps it for a human to apply (see proposals.py).
The contest is passed by the service, never by the model, which only sets the arguments declared in the tool schema:
they are cast and clamped here, failures become a short error for the model and results are capped in size.
"""
import json
import logging
from dataclasses import dataclass
from typing import Callable

from admin_panel import stats_service
from admin_panel.models import ContestCriterion, Section
from ai_assistant import proposals
from core import util_methods

logger = logging.getLogger(__name__)

MAX_TOOL_RESULT_CHARS = 6000
DEFAULT_MEMBERS_PAGE_SIZE = 10
MAX_MEMBERS_PAGE_SIZE = 20
MAX_ARG_CHARS = 100


class ToolError(Exception):
    """A bad tool argument or a refused request, its message (and `details`) are shown to the model"""

    def __init__(self, message, details=None):
        super().__init__(message)
        self.details = details or {}


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    properties: dict  # JSON schema of the arguments, also used to validate and clamp them
    run: Callable  # run(contest, **arguments) -> JSON serialisable data
    required: tuple = ()
    # a raw tool gets the arguments as the model sent them (nested items) and the state of the answer, which collects
    # what it produces for the service: run(contest, state, arguments)
    raw: bool = False

    def declaration(self):
        parameters = {"type": "object", "properties": self.properties}
        if self.required:  # an empty `required` list is not valid in every JSON schema dialect
            parameters["required"] = list(self.required)
        return {"name": self.name, "description": self.description, "parameters": parameters}


DATE_PROPERTIES = {
    "start_date": {"type": "string", "description": "First day, YYYY-MM-DD"},
    "end_date": {"type": "string", "description": "Last day (inclusive), YYYY-MM-DD"},
}


def _list_members(contest, **arguments):
    """A page of members without the ids that the model does not need, to keep it small"""
    page = stats_service.members_stats(contest, **{"page_size": DEFAULT_MEMBERS_PAGE_SIZE, **arguments})
    for row in page["results"]:
        row.pop("person_id", None)
        row["groups"] = [group["name"] for group in row["groups"]]
    return page


def _list_sections_and_criteria(contest):
    """Sections in display order with their criteria, compact so that big contests still fit in the result size cap"""
    sections = list(Section.objects.filter(contest=contest).order_by("position", "id"))
    by_section = {section.id: [] for section in sections}
    for criterion in ContestCriterion.objects.filter(contest=contest).order_by("order_in_section", "label"):
        row = {"id": str(criterion.id), "label": criterion.label, "resourcetype": type(criterion).__name__,
               "points": criterion.points, "active": criterion.active, "visible": criterion.visible}
        for field in proposals.TYPE_FIELDS[type(criterion)]:
            value = getattr(criterion, field)
            row[field] = [option["label"] for option in value] if field == "options" else value
        by_section[criterion.section_id].append(row)
    return {"sections": [{"id": str(section.id), "label": section.label, "position": section.position,
                          "criteria": by_section[section.id]} for section in sections]}


def _propose_criteria(contest, state, arguments):
    """Dry-runs the proposal. A valid one is kept in `state` for the service to store, the contest is not changed"""
    items = arguments.get("items")
    if isinstance(items, str):  # a model sometimes sends a nested array as a JSON encoded string
        try:
            items = json.loads(items)
        except ValueError:
            pass
    try:
        proposal = proposals.validate_proposal(contest, arguments.get("summary"), items)
    except proposals.ProposalInvalid as error:
        raise ToolError(error.message, {"item_errors": error.errors} if error.errors else None)
    state["proposal"] = proposal  # a later valid proposal of the same answer replaces an earlier one
    return {"valid": True, "items": len(proposal["items"]),
            "sections_to_create": sorted({item["section"]["label"] for item in proposal["items"]
                                          if item["section"]["id"] is None}),
            "note": "Nothing was created. A proposal card is shown to the user, who must click Apply for the criteria "
                    "to be created."}


def _criterion_schema():
    return {
        "type": "object",
        "properties": {
            "resourcetype": {"type": "string", "enum": list(proposals.CRITERION_TYPES),
                             "description": "NumberCriterion: a number the member enters, between lower_bound and "
                                            "upper_bound. CheckboxCriterion: done or not done. RadioCriterion: the "
                                            "member picks ONE option and gets its points. MultiCheckboxCriterion: "
                                            "the member picks SEVERAL options and gets the sum of their points. "
                                            "UserInputCriterion: free text."},
            "label": {"type": "string", "description": "Title shown to members, at most 128 characters."},
            "description": {"type": "string", "description": "One sentence telling members what to record, at most "
                                                              "256 characters. Never empty."},
            "points": {"type": "integer",
                       "description": "NumberCriterion: points per unit entered. CheckboxCriterion: points when "
                                      "checked. Radio and MultiCheckbox: send 0, the points are those of the options."},
            "lower_bound": {"type": "integer",
                            "description": "NumberCriterion only. Smallest allowed number, default 0."},
            "upper_bound": {"type": "integer", "description": "NumberCriterion only. Largest allowed number, must be "
                                                              "greater than lower_bound. Default 20."},
            "checked_label": {"type": "string", "description": "CheckboxCriterion only. Text of the checked state, at "
                                                               "most 15 characters (like Yes)."},
            "unchecked_label": {"type": "string", "description": "CheckboxCriterion only. Text of the unchecked state, "
                                                                 "at most 15 characters (like No)."},
            "options": {"type": "array", "description": "RadioCriterion and MultiCheckboxCriterion only, 2 to 12. "
                                                        "`points` is what the member gets for choosing the option: "
                                                        "any integer, options can differ and several can score, 0 for "
                                                        "an option that scores nothing, negative to penalise it. At "
                                                        "least one option must have points above 0.",
                        "items": {"type": "object", "properties": {"label": {"type": "string"},
                                                                    "points": {"type": "integer"}},
                                  "required": ["label", "points"]}},
            "allow_multiline": {"type": "boolean", "description": "UserInputCriterion only. Long text answers."},
        },
        "required": ["resourcetype", "label", "description", "points"],
    }


def _propose_properties():
    return {
        "summary": {"type": "string", "description": "One or two sentences describing the proposal, in the user's "
                                                     "language."},
        "items": {"type": "array", "description": f"1 to {proposals.MAX_ITEMS} criteria to create.", "items": {
            "type": "object",
            "properties": {
                "section": {"type": "object",
                            "description": "Where the criterion goes: the `id` of an existing section (from "
                                           "list_sections_and_criteria), or a `label` to create a new section (items "
                                           "with the same label share it).",
                            "properties": {"id": {"type": "string"}, "label": {"type": "string"}}},
                "criterion": _criterion_schema(),
            },
            "required": ["section", "criterion"]}},
    }


TOOLS = {tool.name: tool for tool in [
    Tool("get_contest_overview",
         "Contest-wide numbers for a period: members by role, active members, submissions, points and a per day "
         "series.",
         DATE_PROPERTIES, stats_service.contest_overview),
    Tool("list_members",
         "Participants with points, rank (equal points share a rank), submissions, active days, last submission date, "
         "country and groups, highest points first unless `ordering` says otherwise. Use it to search a member by name "
         "and to get the top or bottom members (with a small page_size).",
         {"search": {"type": "string", "description": "Text to look for in the username, first name or last name"},
          "ordering": {"type": "string", "enum": [prefix + name for name in stats_service.MEMBER_ORDERINGS
                                                  for prefix in ("", "-")],
                       "description": "A leading - means descending. Default -total_points"},
          "group_id": {"type": "string", "description": "An id from get_groups_stats"},
          "page": {"type": "integer", "minimum": 1},
          "page_size": {"type": "integer", "minimum": 1, "maximum": MAX_MEMBERS_PAGE_SIZE,
                        "description": f"Default {DEFAULT_MEMBERS_PAGE_SIZE}"},
          **DATE_PROPERTIES},
         _list_members),
    Tool("get_member_detail",
         "Points per criterion and per day of one participant, plus their rank and groups.",
         {"member_id": {"type": "string",
                        "description": "The `id` of a member returned by list_members"},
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
    Tool("list_sections_and_criteria",
         "The sections of the contest in order, each with its criteria (id, label, type, points, active/visible and "
         "the type specific settings). Read-only. Call it before proposing criteria, to avoid duplicates and to reuse "
         "existing sections.",
         {}, _list_sections_and_criteria),
    Tool("propose_criteria",
         "Prepares a proposal of new criteria (and sections) for the user to review. It does NOT create anything: the "
         "user must click Apply on the proposal card. The proposal is validated, errors are returned per item (index "
         "starting at 0) so that you can fix them and call the tool again with all the items. A later valid call "
         f"replaces the earlier proposal of the answer. At most {proposals.MAX_ITEMS} items per proposal.",
         _propose_properties(), _propose_criteria, required=("summary", "items"), raw=True),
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


def execute_tool(contest, name, arguments, state):
    """
    Runs a tool call of the model on the contest. Returns (response, trace): `response` is the dict sent back to the
    model ({"result": ...} or {"error": "..."}) and `trace` the compact record kept with the message.
    `state` is a dict shared by the calls of one answer, the tools that produce something for the service put it there.
    """
    arguments = arguments if isinstance(arguments, dict) else {}
    trace = {"name": name, "args": {str(k): str(v)[:MAX_ARG_CHARS] for k, v in arguments.items()}, "ok": False}
    tool = TOOLS.get(name)
    if tool is None:
        return {"error": f"Unknown tool '{name}'. Available tools: {', '.join(TOOLS)}."}, trace
    try:
        if tool.raw:
            result = tool.run(contest, state, arguments)
        else:
            result = tool.run(contest, **_clean_arguments(tool, arguments))
        response = {"result": _capped(result)}
        trace["ok"] = True
    except ToolError as error:
        response = {"error": str(error), **error.details}
    except (stats_service.StatsValueError, stats_service.StatsNotFound) as error:
        response = {"error": str(error)}
    except Exception:
        logger.exception("AI tool %s failed", name)
        response = {"error": "The tool failed unexpectedly."}
    return response, trace
