"""
Criteria proposed by the AI assistant. `validate_proposal` dry-runs the items through the serializers of the criteria
and sections endpoints (rolled back) and returns the proposal stored on the assistant message, `apply_proposal` runs the
same code committed, all or nothing, when an admin clicks Apply (everything is validated again then).
A proposal: {"status": pending|applied|dismissed, "summary", "items": [{"section": {"id" | None, "label"}, "criterion":
{resourcetype, label, description, points, ...}}], "result": None | {"created", "sections_created", ...}}
"""
import uuid

from django.db import transaction
from django.db.models import Max
from django.utils import timezone
from django.utils.translation import gettext, ngettext

from admin_panel.models import (CheckboxCriterion, ContestCriterion, MultiCheckboxCriterion, NumberCriterion,
                                RadioCriterion, Section, UserInputCriterion)
from admin_panel.serializers import ContestPolymorphicCriterionSerializer, SectionSerializer
from core import util_methods
from core.models import Contest

MAX_ITEMS = 20
MAX_OPTIONS = 12
MAX_OPTION_LABEL_CHARS = 100
MAX_OPTION_POINTS = 1000  # also the limit of the option points contract

PENDING, APPLIED, DISMISSED = "pending", "applied", "dismissed"

# the writable fields every criterion has, then the ones of each type (the serializers are the validation authority)
COMMON_FIELDS = ("resourcetype", "label", "description", "points")
TYPE_FIELDS = {
    NumberCriterion: ("lower_bound", "upper_bound"),
    CheckboxCriterion: ("checked_label", "unchecked_label"),
    MultiCheckboxCriterion: ("options", "partial_points"),
    RadioCriterion: ("options",),
    UserInputCriterion: ("allow_multiline",),
}
# the resourcetype strings of the serializers (rest_polymorphic uses the model's class name)
CRITERION_TYPES = {model.__name__: model for model in TYPE_FIELDS}


class ProposalInvalid(Exception):
    """`message` is for the model / the admin, `errors` the per item ones: [{"index": 0, "errors": {field: [text]}}]"""

    def __init__(self, message, errors=None):
        super().__init__(message)
        self.message = message
        self.errors = errors or []


class _ContestRequest:
    """The criteria serializers find the contest through `context["request"]` (util_methods.get_current_contest reads
    its `contest_id` url kwarg): a minimal stand-in for the request that proposals do not have."""

    def __init__(self, contest):
        self.kwargs = {"contest_id": contest.id}


def _normalize_section_ref(raw):
    """Returns ({"id": str | None, "label": str | None}, errors)"""
    if not isinstance(raw, dict):
        return None, [gettext("section must be an object with an `id` of an existing section or a `label`")]
    section_id, label = raw.get("id"), raw.get("label")
    if section_id not in (None, ""):
        try:
            return {"id": str(uuid.UUID(str(section_id))), "label": None}, []
        except ValueError:
            return None, [gettext("section.id is not a valid id, use an id returned by list_sections_and_criteria "
                                  "or give a section `label` instead")]
    if not isinstance(label, str) or not label.strip():
        return None, [gettext("section needs the `id` of an existing section or a `label` for a new one")]
    return {"id": None, "label": label.strip()}, []


def _normalize_options(options):
    """The model writes options as [{label, points}]. The ids that the members' answers refer to are generated and
    is_correct follows from the points (the shape of the option points contract: an option scores when points > 0)"""
    if not isinstance(options, list) or not all(isinstance(option, dict) for option in options):
        return None, [gettext("options must be a list of {label, points} objects")]
    if not 2 <= len(options) <= MAX_OPTIONS:
        return None, [gettext("options must have between 2 and %(max)d entries") % {"max": MAX_OPTIONS}]
    cleaned = []
    for option in options:
        label, points = option.get("label"), util_methods.to_int(option.get("points"))
        if not isinstance(label, str) or not label.strip() or len(label.strip()) > MAX_OPTION_LABEL_CHARS:
            return None, [gettext("every option needs a label of at most %(max)d characters")
                          % {"max": MAX_OPTION_LABEL_CHARS}]
        if points is None or abs(points) > MAX_OPTION_POINTS:
            return None, [gettext("every option needs integer points between -%(max)d and %(max)d")
                          % {"max": MAX_OPTION_POINTS}]
        cleaned.append({"id": str(uuid.uuid4()), "label": label.strip(), "points": points, "is_correct": points > 0})
    if not any(option["is_correct"] for option in cleaned):
        return None, [gettext("at least one option needs points above 0")]
    return cleaned, []


def _normalize_criterion(raw):
    """Returns (criterion payload without section and order, errors {field: [text]})"""
    if not isinstance(raw, dict):
        return None, {"criterion": [gettext("criterion must be an object")]}
    raw = {key: value for key, value in raw.items() if value is not None}
    wanted = raw.get("resourcetype")
    resource_type = next((name for name in CRITERION_TYPES if str(wanted).lower() == name.lower()), None)
    if resource_type is None:
        choices = ", ".join(CRITERION_TYPES)
        return None, {"resourcetype": [gettext("must be one of: %(choices)s") % {"choices": choices}]}
    allowed = COMMON_FIELDS + TYPE_FIELDS[CRITERION_TYPES[resource_type]]
    unknown = sorted(str(key) for key in raw if key not in allowed)
    if unknown:
        return None, {"criterion": [gettext("unknown field(s) for %(type)s: %(fields)s. Allowed fields: %(allowed)s")
                                    % {"type": resource_type, "fields": ", ".join(unknown),
                                       "allowed": ", ".join(allowed)}]}
    payload = {**raw, "resourcetype": resource_type}
    errors = {}
    if "options" in allowed:
        payload["options"], option_errors = _normalize_options(raw.get("options"))
        if option_errors:
            errors["options"] = option_errors
        else:  # the best score: the highest option of a radio, the sum of the scoring options of a multi checkbox
            scores = [option["points"] for option in payload["options"]]
            payload["points"] = max(scores) if resource_type == "RadioCriterion" else sum(p for p in scores if p > 0)
    if resource_type == "NumberCriterion":
        lower, upper = util_methods.to_int(raw.get("lower_bound", 0)), util_methods.to_int(raw.get("upper_bound", 20))
        if lower is not None and upper is not None and upper <= lower:
            errors["upper_bound"] = [gettext("upper_bound must be greater than lower_bound")]
    return payload, errors


def _normalize_items(raw_items):
    """Returns ([(index, {"section", "criterion"})] of the well formed items, [{"index", "errors"}])"""
    if not isinstance(raw_items, list) or not raw_items:
        raise ProposalInvalid(gettext("items must be a non empty list"))
    if len(raw_items) > MAX_ITEMS:
        raise ProposalInvalid(gettext("a proposal has at most %(max)d items, propose the rest in a second step")
                              % {"max": MAX_ITEMS})
    items, errors = [], []
    for index, raw in enumerate(raw_items):
        if not isinstance(raw, dict):
            errors.append({"index": index,
                           "errors": {"item": [gettext("must be an object with section and criterion")]}})
            continue
        section, section_errors = _normalize_section_ref(raw.get("section"))
        criterion, criterion_errors = _normalize_criterion(raw.get("criterion"))
        item_errors = {**({"section": section_errors} if section_errors else {}), **criterion_errors}
        if item_errors:
            errors.append({"index": index, "errors": item_errors})
        else:
            items.append((index, {"section": section, "criterion": criterion}))
    return items, errors


def _stored_criterion(instance):
    """The create payload of a saved criterion (defaults made explicit, no section nor order). Blank texts are left
    out: the serializer takes an omitted text but refuses a blank one, and the payload must be valid when applied."""
    fields = COMMON_FIELDS + TYPE_FIELDS[type(instance)]
    values = {field: getattr(instance, field) for field in fields if field != "resourcetype"}
    values = {field: value for field, value in values.items() if value != ""}
    return {"resourcetype": type(instance).__name__, **values}


def _materialize(contest, items, commit):
    """Creates the sections and criteria of the (index, item) pairs with the real serializers, appended at the end of
    the contest like the frontend does, in a transaction kept only when `commit` is true and nothing failed.
    Returns (created, sections_created, resolved items, errors)."""
    context = {"request": _ContestRequest(contest)}
    created, sections_created, resolved, errors = [], [], [], []
    with transaction.atomic():
        Contest.objects.select_for_update().get(pk=contest.pk)  # appends of concurrent applies must not interleave
        sections = list(Section.objects.filter(contest=contest).order_by("position", "id"))
        by_id = {str(section.id): section for section in sections}
        by_label = {}
        for section in sections:
            by_label.setdefault(section.label.strip().casefold(), section)
        next_position = max((section.position for section in sections), default=-1) + 1
        next_order = {}
        new_sections = set()
        for index, item in items:
            reference = item["section"]
            if reference["id"]:
                section = by_id.get(reference["id"])
                if section is None:  # also what a section of another contest looks like
                    errors.append({"index": index, "errors": {"section": [
                        gettext("section %(id)s does not exist in this contest") % {"id": reference["id"]}]}})
                    continue
            else:
                section = by_label.get(reference["label"].casefold())
                if section is None:
                    serializer = SectionSerializer(data={"label": reference["label"], "position": next_position},
                                                   context=context)
                    if not serializer.is_valid():
                        errors.append({"index": index, "errors": {"section": serializer.errors}})
                        continue
                    section = serializer.save()
                    next_position += 1
                    by_label[reference["label"].casefold()] = section
                    new_sections.add(section.id)
                    sections_created.append({"id": str(section.id), "label": section.label})
            if section.id not in next_order:
                top = ContestCriterion.objects.filter(section=section).aggregate(top=Max("order_in_section"))["top"]
                next_order[section.id] = 0 if top is None else top + 1
            payload = {**item["criterion"], "section": str(section.id), "order_in_section": next_order[section.id]}
            serializer = ContestPolymorphicCriterionSerializer(data=payload, context=context)
            if not serializer.is_valid():
                errors.append({"index": index, "errors": serializer.errors})
                continue
            instance = serializer.save()
            next_order[section.id] += 1
            created.append({"criterion_id": str(instance.id), "section_id": str(section.id), "label": instance.label,
                            "resourcetype": type(instance).__name__})
            resolved.append({"section": {"id": None if section.id in new_sections else str(section.id),
                                         "label": section.label},
                             "criterion": _stored_criterion(instance)})
        if errors or not commit:
            transaction.set_rollback(True)
    return created, sections_created, resolved, errors


def _summary(items):
    """The text of the proposal card, in the language of the request"""
    sections = {item["section"]["id"] or item["section"]["label"].casefold() for item in items}
    return gettext("%(criteria)s in %(sections)s") % {
        "criteria": ngettext("%(count)d criterion", "%(count)d criteria", len(items)) % {"count": len(items)},
        "sections": ngettext("%(count)d section", "%(count)d sections", len(sections)) % {"count": len(sections)}}


def validate_proposal(contest, raw_items):
    """Dry-runs what the model proposes, nothing is written. Returns the normalized pending proposal or raises
    ProposalInvalid with the errors of every item, so that the model can fix them all at once."""
    items, errors = _normalize_items(raw_items)
    _, _, resolved, dry_run_errors = _materialize(contest, items, commit=False)
    errors = sorted(errors + dry_run_errors, key=lambda error: error["index"])
    if errors:
        raise ProposalInvalid(gettext("Some items are invalid, fix them and call propose_criteria again with ALL the "
                                      "items"), errors)
    return {"status": PENDING, "summary": _summary(resolved), "items": resolved, "result": None}


def apply_proposal(contest, message, person):
    """Creates what a pending proposal describes, all or nothing. The caller holds the lock of the message row and has
    checked that it is pending. Raises ProposalInvalid (nothing is created) when the contest changed since, returns the
    updated proposal, already stored on the message."""
    proposal = message.proposal
    items = list(enumerate(proposal["items"]))
    created, sections_created, _, errors = _materialize(contest, items, commit=True)
    if errors:
        raise ProposalInvalid(gettext("The proposal can not be applied any more, nothing was created. Ask the "
                                      "assistant for a new one"), errors)
    proposal = {**proposal, "status": APPLIED,
                "result": {"created": created, "sections_created": sections_created,
                           "applied_at": util_methods.utc_iso(timezone.now()),
                           "applied_by": person.username}}
    message.proposal = proposal
    message.save(update_fields=["proposal"])
    return proposal

