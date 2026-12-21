"""
Contest criteria proposed by the AI assistant, and the human approved application of such a proposal.

The assistant never writes to the contest. Its `propose_criteria` tool only calls `validate_proposal`, which dry-runs the
items through the SAME serializers the criteria and sections endpoints use (inside a transaction that is rolled back) and
returns a normalized proposal that is stored on the assistant message. When a contest admin clicks Apply, `apply_proposal`
runs the very same code again, this time committed, in one transaction: either every section and criterion is created or
nothing is. The contest may have changed since the proposal was made, so everything is validated again at apply time.

A proposal looks like (see the contract of the feature for real examples):
    {"status": "pending" | "applied" | "dismissed", "summary": str,
     "items": [{"section": {"id": uuid | None, "label": str}, "criterion": {resourcetype, label, description, points,
                ...fields of the type}}],
     "result": None | {"created": [...], "sections_created": [...], "applied_at": iso, "applied_by": username}}
`order_in_section` and the position of new sections are not part of a proposal: they are appended at apply time.
"""
import uuid

from django.db import transaction
from django.db.models import Max
from django.utils import timezone
from django.utils.translation import gettext

from admin_panel.models import (CheckboxCriterion, ContestCriterion, MultiCheckboxCriterion, NumberCriterion,
                                RadioCriterion, Section, UserInputCriterion)
from admin_panel.serializers import ContestPolymorphicCriterionSerializer, SectionSerializer
from core.models import Contest

MAX_ITEMS = 20
MAX_SUMMARY_CHARS = 300
MAX_OPTIONS = 12
MAX_OPTION_LABEL_CHARS = 100
MAX_SECTION_LABEL_CHARS = 120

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
# the resourcetype strings of the serializers (rest_polymorphic uses the model's object name)
CRITERION_TYPES = {model._meta.object_name: model for model in TYPE_FIELDS}


class ProposalInvalid(Exception):
    """`message` is for the model / the admin, `errors` the per item errors: [{"index": 0, "errors": {field: [text]}}]"""

    def __init__(self, message, errors=None):
        super().__init__(message)
        self.message = message
        self.errors = errors or []


class _ContestRequest:
    """
    The criteria serializers find the contest through `context["request"]` (util_methods.get_current_contest reads the
    `contest_id` url kwarg of the request). The proposals have no http request of their own, this is a minimal stand-in.
    """

    def __init__(self, contest):
        self.kwargs = {"contest_id": contest.id}


def _plain(errors):
    """Serializer errors as plain JSON friendly dicts / lists / strings"""
    if isinstance(errors, dict):
        return {str(key): _plain(value) for key, value in errors.items()}
    if isinstance(errors, (list, tuple)):
        return [_plain(value) for value in errors]
    return str(errors)


def _as_int(value):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------------------------------------------------
# the shape of what the model sends: cleaned without touching the database, everything else is left to the serializers
# ---------------------------------------------------------------------------------------------------------------------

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
    label = label.strip()
    if len(label) > MAX_SECTION_LABEL_CHARS:
        return None, [gettext("section.label must be at most %(max)d characters") % {"max": MAX_SECTION_LABEL_CHARS}]
    return {"id": None, "label": label}, []


def _normalize_options(options, resource_type):
    """Options are written by the model as [{label, is_correct}], the ids the members' answers refer to are generated"""
    if not isinstance(options, list) or not all(isinstance(option, dict) for option in options):
        return None, [gettext("options must be a list of {label, is_correct} objects")]
    if not 2 <= len(options) <= MAX_OPTIONS:
        return None, [gettext("options must have between 2 and %(max)d entries") % {"max": MAX_OPTIONS}]
    cleaned, errors = [], []
    for option in options:
        label, correct = option.get("label"), option.get("is_correct", False)
        if not isinstance(label, str) or not label.strip() or len(label.strip()) > MAX_OPTION_LABEL_CHARS:
            errors.append(gettext("every option needs a label of at most %(max)d characters")
                          % {"max": MAX_OPTION_LABEL_CHARS})
            break
        if not isinstance(correct, bool):
            errors.append(gettext("option.is_correct must be true or false"))
            break
        cleaned.append({"id": str(uuid.uuid4()), "label": label.strip(), "is_correct": correct})
    if errors:
        return None, errors
    correct_count = sum(option["is_correct"] for option in cleaned)
    if resource_type == "RadioCriterion" and correct_count != 1:
        return None, [gettext("a radio criterion needs exactly one correct option")]
    if resource_type == "MultiCheckboxCriterion" and correct_count < 1:
        return None, [gettext("a multi checkbox criterion needs at least one correct option")]
    return cleaned, []


def _normalize_criterion(raw):
    """Returns (criterion payload without section and order, errors {field: [text]})"""
    if not isinstance(raw, dict):
        return None, {"criterion": [gettext("criterion must be an object")]}
    raw = {key: value for key, value in raw.items() if value is not None}
    wanted = raw.get("resourcetype")
    resource_type = next((name for name in CRITERION_TYPES if str(wanted).lower() == name.lower()), None)
    if resource_type is None:
        return None, {"resourcetype": [gettext("must be one of: %(choices)s") % {"choices": ", ".join(CRITERION_TYPES)}]}
    allowed = COMMON_FIELDS + TYPE_FIELDS[CRITERION_TYPES[resource_type]]
    unknown = sorted(str(key) for key in raw if key not in allowed)
    if unknown:
        return None, {"criterion": [gettext("unknown field(s) for %(type)s: %(fields)s. Allowed fields: %(allowed)s")
                                    % {"type": resource_type, "fields": ", ".join(unknown),
                                       "allowed": ", ".join(allowed)}]}
    payload = {**raw, "resourcetype": resource_type}
    errors = {}
    if "options" in allowed:
        payload["options"], option_errors = _normalize_options(raw.get("options"), resource_type)
        if option_errors:
            errors["options"] = option_errors
    if resource_type == "NumberCriterion":
        lower, upper = _as_int(raw.get("lower_bound", 0)), _as_int(raw.get("upper_bound", 20))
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
            errors.append({"index": index, "errors": {"item": [gettext("must be an object with section and criterion")]}})
            continue
        section, section_errors = _normalize_section_ref(raw.get("section"))
        criterion, criterion_errors = _normalize_criterion(raw.get("criterion"))
        item_errors = {**({"section": section_errors} if section_errors else {}), **criterion_errors}
        if item_errors:
            errors.append({"index": index, "errors": item_errors})
        else:
            items.append((index, {"section": section, "criterion": criterion}))
    return items, errors


# ---------------------------------------------------------------------------------------------------------------------
# the dry run and the application: one code path, committed or not
# ---------------------------------------------------------------------------------------------------------------------

def _stored_criterion(instance):
    """
    The complete create payload of a saved criterion (defaults made explicit, no section nor order). Blank texts (the
    default of the checkbox labels) are left out: the serializer takes an omitted text but refuses a blank one, and the
    stored payload must be accepted again when it is applied.
    """
    fields = COMMON_FIELDS + TYPE_FIELDS[type(instance)]
    values = {field: getattr(instance, field) for field in fields if field != "resourcetype"}
    values = {field: value for field, value in values.items() if value != ""}
    return {"resourcetype": type(instance)._meta.object_name, **values}


def _materialize(contest, items, commit):
    """
    Creates the sections and criteria of the (index, item) pairs with the real serializers, appended at the end of the
    contest like the frontend does (sections.length / criteria.length), in a transaction that is kept only when
    `commit` is true and nothing failed. Returns (created, sections_created, resolved items, errors).
    """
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
                        errors.append({"index": index, "errors": {"section": _plain(serializer.errors)}})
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
                errors.append({"index": index, "errors": _plain(serializer.errors)})
                continue
            instance = serializer.save()
            next_order[section.id] += 1
            created.append({"criterion_id": str(instance.id), "section_id": str(section.id), "label": instance.label,
                            "resourcetype": type(instance)._meta.object_name})
            resolved.append({"section": {"id": None if section.id in new_sections else str(section.id),
                                         "label": section.label},
                             "criterion": _stored_criterion(instance)})
        if errors or not commit:
            transaction.set_rollback(True)
    return created, sections_created, resolved, errors


def validate_proposal(contest, summary, raw_items):
    """
    Dry-runs what the model proposes. Returns the normalized pending proposal or raises ProposalInvalid with the errors
    of every item, so that the model can fix them all at once. Nothing is written.
    """
    items, errors = _normalize_items(raw_items)
    _, _, resolved, dry_run_errors = _materialize(contest, items, commit=False)
    errors = sorted(errors + dry_run_errors, key=lambda error: error["index"])
    if errors:
        raise ProposalInvalid(gettext("Some items are invalid, fix them and call propose_criteria again with ALL the "
                                      "items"), errors)
    summary = summary.strip()[:MAX_SUMMARY_CHARS] if isinstance(summary, str) else ""
    return {"status": PENDING, "summary": summary, "items": resolved, "result": None}


def apply_proposal(contest, message, person):
    """
    Creates what a pending proposal describes, all or nothing. The caller holds the lock of the message row and has
    checked that it is pending. Raises ProposalInvalid (nothing is created) when the contest changed in a way that makes
    an item invalid. Returns the updated proposal, already stored on the message.
    """
    proposal = message.proposal
    items = list(enumerate(proposal["items"]))
    created, sections_created, _, errors = _materialize(contest, items, commit=True)
    if errors:
        raise ProposalInvalid(gettext("The proposal can not be applied any more, nothing was created. Ask the "
                                      "assistant for a new one"), errors)
    proposal = {**proposal, "status": APPLIED,
                "result": {"created": created, "sections_created": sections_created,
                           "applied_at": timezone.now().strftime("%Y-%m-%dT%H:%M:%SZ"),
                           "applied_by": person.username}}
    message.proposal = proposal
    message.save(update_fields=["proposal"])
    return proposal

