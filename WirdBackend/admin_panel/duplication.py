"""
Copying of criteria, sections and whole contests ("duplicate" actions of the admin panel).

Only the contest structure is copied (sections and their criteria). Members, groups, point records,
announcements, photo, export jobs, ... are never copied. Every public function is atomic.
"""
import copy
import secrets
import string

from django.db import transaction
from django.db.models import Max
from django.utils.translation import gettext

from core.models import Contest, ContestPerson
from .models import Section, ContestCriterion

CONTEST_CODE_LENGTH = 8
CONTEST_CODE_ALPHABET = string.ascii_lowercase + string.digits


def copy_name(model, field_name, value):
    """`value` + localized " (copy)" suffix, the original is truncated so the result fits the field."""
    suffix = gettext("copy_suffix")
    max_length = model._meta.get_field(field_name).max_length
    return f"{value[:max_length - len(suffix) - 1].rstrip()} {suffix}"


def _clone(instance, **overrides):
    """An unsaved copy of a model instance (any concrete subclass) with a new primary key.

    Every concrete field is copied (deeply, for JSON and array fields) except the primary key / parent link,
    which the new instance generates itself.
    """
    values = {field.attname: copy.deepcopy(getattr(instance, field.attname))
              for field in instance._meta.concrete_fields if not field.primary_key}
    values.update(overrides)
    return type(instance)(**values)


def _copy_criteria(criteria, section):
    """Copy criteria (same labels and order) into `section`."""
    for criterion in criteria:
        _clone(criterion, section_id=section.id, contest_id=section.contest_id).save()


def _next_value(queryset, field):
    highest = queryset.aggregate(highest=Max(field))["highest"]
    return 0 if highest is None else highest + 1


@transaction.atomic
def duplicate_criterion(criterion):
    """Copy a criterion next to the original: same section, placed last, label gets the copy suffix."""
    siblings = ContestCriterion.objects.filter(section_id=criterion.section_id)
    copied = _clone(criterion,
                    label=copy_name(ContestCriterion, "label", criterion.label),
                    order_in_section=_next_value(siblings, "order_in_section"))
    copied.save()
    return copied


@transaction.atomic
def duplicate_section(section):
    """Copy a section (label gets the copy suffix, placed last) with all its criteria."""
    contest_sections = Section.objects.filter(contest_id=section.contest_id)
    copied = _clone(section,
                    label=copy_name(Section, "label", section.label),
                    position=_next_value(contest_sections, "position"))
    copied.save()
    _copy_criteria(ContestCriterion.objects.filter(section=section), copied)
    return copied


def _new_contest_code():
    while True:
        code = "".join(secrets.choice(CONTEST_CODE_ALPHABET) for _ in range(CONTEST_CODE_LENGTH))
        if not Contest.objects.filter(contest_id=code).exists():
            return code


@transaction.atomic
def duplicate_contest(contest, owner):
    """Copy a contest's name, dates, sections and criteria into a new contest owned by `owner`."""
    copied = Contest.objects.create(contest_id=_new_contest_code(),
                                    name=copy_name(Contest, "name", contest.name),
                                    start_date=contest.start_date,
                                    end_date=contest.end_date)
    ContestPerson.objects.create(contest=copied, person=owner, contest_role=ContestPerson.ContestRole.CONTEST_OWNER)

    criteria_by_section = {}
    for criterion in ContestCriterion.objects.filter(contest=contest):
        criteria_by_section.setdefault(criterion.section_id, []).append(criterion)
    for section in Section.objects.filter(contest=contest).order_by("position"):
        copied_section = _clone(section, contest_id=copied.id)
        copied_section.save()
        _copy_criteria(criteria_by_section.get(section.id, []), copied_section)
    return copied
