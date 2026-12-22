"""
Criteria proposed by the AI assistant, saved through the serializers of the criteria and sections endpoints: rolled back
to validate a proposal, committed when an admin clicks Apply.

An item is {"action", "section": {"id" (None: to be created), "label"}, "criterion": {...}}; an edit of an existing
criterion also has "criterion_id", "label" (the current one) and "before", and `criterion` holds only what changes.
"""
from django.db import transaction
from django.db.models import Max
from django.http import Http404
from django.utils.translation import gettext
from rest_framework.exceptions import ValidationError
from rest_framework.generics import get_object_or_404

from admin_panel.models import ContestCriterion, Section
from admin_panel.serializers import ContestPolymorphicCriterionSerializer, SectionSerializer
from core.models import Contest

MAX_ITEMS = 20
# decided here or by the server, never part of a proposed criterion
SERVER_FIELDS = ("id", "contest", "section", "section_info", "order_in_section", "maximum_possible_points")


def _serialize(criterion, context):
    return ContestPolymorphicCriterionSerializer(criterion, context=context).data


def sections_and_criteria(contest, context):
    """The sections in order with their criteria, without empty values to keep it short"""
    criteria = ContestPolymorphicCriterionSerializer(
        ContestCriterion.objects.filter(contest=contest).order_by("order_in_section"),
        many=True, context=context).data
    by_section = {}
    for criterion in criteria:
        row = {key: value for key, value in criterion.items()
               if key not in SERVER_FIELDS[1:] and value not in ("", None, [])}
        if "options" in row:  # the model only deals with labels and points, the server keeps the ids
            row["options"] = [{"label": option["label"], "points": option.get("points")} for option in row["options"]]
        by_section.setdefault(criterion["section_info"]["id"], []).append(row)
    return [{"id": str(section.id), "label": section.label, "criteria": by_section.get(str(section.id), [])}
            for section in Section.objects.filter(contest=contest).order_by("position", "id")]


def _section(contest, context, reference):
    """The section of an `id` or a `label`, created when no section of the contest has that label"""
    sections = Section.objects.filter(contest=contest)
    if reference.get("id"):
        return get_object_or_404(sections, id=reference["id"])
    label = str(reference.get("label", "")).strip()
    section = sections.filter(label__iexact=label).first()
    if section is None:
        position = sections.aggregate(last=Max("position", default=-1))["last"] + 1
        serializer = SectionSerializer(data={"label": label, "position": position}, context=context)
        serializer.is_valid(raise_exception=True)
        section = serializer.save()
    return section


def _section_ref(section, old_section_ids):
    return {"id": str(section.id) if section.id in old_section_ids else None, "label": section.label}


def _check_edit(instance, old, data, before):
    """An edit keeps the type, and applying it needs the fields it changes to still be what the card showed"""
    if data.setdefault("resourcetype", old["resourcetype"]) != old["resourcetype"]:
        raise ValidationError(gettext("the type of a criterion can not be changed, offer a new criterion instead"))
    if before is not None and any(
            str(instance.section_id) != value["id"] if field == "section" else old.get(field) != value
            for field, value in before.items()):
        raise ValidationError(gettext("the criterion changed since the proposal was made"))


def _keep_option_ids(instance, data):
    """Members' answers refer to option ids, the model only knows labels: kept labels keep their id"""
    if isinstance(data.get("options"), list):
        ids = {option["label"]: option["id"] for option in instance.options}
        data["options"] = [{"id": ids[option["label"]], **option}
                           if isinstance(option, dict) and option.get("label") in ids else option
                           for option in data["options"]]


def _place(contest, context, instance, data, reference):
    """Puts a new or moved criterion at the end of the referred section"""
    section = _section(contest, context, reference)
    if instance is None or section.id != instance.section_id:
        last = ContestCriterion.objects.filter(section=section).aggregate(last=Max("order_in_section", default=-1))
        data.update(section=section.id, order_in_section=last["last"] + 1)


def _created_item(new, section):
    criterion = {key: value for key, value in new.items() if key not in SERVER_FIELDS and value not in ("", None, [])}
    return {"action": "create", "section": section, "criterion": criterion}


def _updated_item(old, new, section, old_section):
    changed = [field for field in old if field not in SERVER_FIELDS and new[field] != old[field]]
    before = {field: old[field] for field in changed}
    if section != old_section:
        before["section"] = old_section
    if not before:
        raise ValidationError(gettext("nothing changes, the criterion already has these values"))
    return {"action": "update", "criterion_id": str(new["id"]), "label": old["label"], "section": section,
            "before": before,
            "criterion": {"resourcetype": new["resourcetype"], **{field: new[field] for field in changed}}}


def _save_item(contest, context, item, old_section_ids):
    """Creates or edits the criterion of one item and returns the item as it is stored"""
    criterion_id, before = item.get("criterion_id"), item.get("before")
    data = {key: value for key, value in (item.get("criterion") or {}).items()
            if key not in SERVER_FIELDS and value is not None}
    instance = old = old_section = None
    if criterion_id:
        instance = get_object_or_404(ContestCriterion.objects.select_for_update(), id=criterion_id, contest=contest)
        old, old_section = _serialize(instance, context), _section_ref(instance.section, old_section_ids)
        _check_edit(instance, old, data, before)
        _keep_option_ids(instance, data)
    elif data.get("resourcetype") == "MultiCheckboxCriterion":
        data.setdefault("partial_points", True)  # every chosen option scores its own points

    # a stored edit only moves the criterion when it did when it was proposed
    if item.get("section") and (before is None or "section" in before):
        _place(contest, context, instance, data, item["section"])
    serializer = ContestPolymorphicCriterionSerializer(instance, data=data, partial=instance is not None,
                                                       context=context)
    serializer.is_valid(raise_exception=True)
    instance = serializer.save()
    new, section = _serialize(instance, context), _section_ref(instance.section, old_section_ids)
    return _updated_item(old, new, section, old_section) if criterion_id else _created_item(new, section)


def save_items(contest, context, items, commit):
    """Saves the items in one transaction, kept only if `commit` and every item is valid. Returns the stored items,
    raises ValidationError({index: errors})."""
    if not isinstance(items, list) or not 0 < len(items) <= MAX_ITEMS:
        raise ValidationError(f"items must be a list of 1 to {MAX_ITEMS} criteria")
    saved, errors = [], {}
    with transaction.atomic():
        Contest.objects.select_for_update().get(pk=contest.pk)  # concurrent saves must not append at the same place
        old_section_ids = set(Section.objects.filter(contest=contest).values_list("id", flat=True))
        for index, item in enumerate(items):
            if not commit:  # `before` is only the server's to write: the model may echo it from an earlier card
                item = {**item, "before": None}
            try:
                saved.append(_save_item(contest, context, item, old_section_ids))
            except (ValidationError, Http404) as error:
                errors[index] = getattr(error, "detail", gettext("no such section or criterion in this contest"))
        if errors or not commit:
            transaction.set_rollback(True)
    if errors:
        raise ValidationError(errors)
    return saved
