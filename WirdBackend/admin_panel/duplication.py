"""
Copying of criteria, sections and whole contests ("duplicate" actions of the admin panel).

Only the contest structure is copied (sections and their criteria). Members, groups, point records,
announcements, photo, export jobs, ... are never copied. Every public function is atomic.
"""
from django.db import transaction
from django.db.models import Max
from django.utils.translation import gettext

from core.models import ContestPerson
from .models import Section, ContestCriterion


def copy_name(model, field_name, value):
    """`value` + localized " (copy)" suffix, the original is truncated so the result fits the field."""
    suffix = gettext("copy_suffix")
    max_length = model._meta.get_field(field_name).max_length
    return f"{value[:max_length - len(suffix) - 1].rstrip()} {suffix}"


def _copy(instance, **changes):
    """Save a loaded instance again as a new row, see "Copying model instances" in the Django docs."""
    instance.pk = instance.id = None
    instance._state.adding = True
    for field, value in changes.items():
        setattr(instance, field, value)
    instance.save()
    return instance


def _copy_section(section, **changes):
    """Copy a section with all its criteria (same labels and order)."""
    criteria = list(ContestCriterion.objects.filter(section_id=section.id))
    copied = _copy(section, **changes)
    for criterion in criteria:
        _copy(criterion, section_id=copied.id, contest_id=copied.contest_id)
    return copied


def _next_value(queryset, field):
    highest = queryset.aggregate(highest=Max(field))["highest"]
    return 0 if highest is None else highest + 1


@transaction.atomic
def duplicate_criterion(criterion):
    """Copy a criterion next to the original: same section, placed last, label gets the copy suffix."""
    siblings = ContestCriterion.objects.filter(section_id=criterion.section_id)
    return _copy(criterion,
                 label=copy_name(ContestCriterion, "label", criterion.label),
                 order_in_section=_next_value(siblings, "order_in_section"))


@transaction.atomic
def duplicate_section(section):
    """Copy a section (label gets the copy suffix, placed last) with all its criteria."""
    contest_sections = Section.objects.filter(contest_id=section.contest_id)
    return _copy_section(section,
                         label=copy_name(Section, "label", section.label),
                         position=_next_value(contest_sections, "position"))


@transaction.atomic
def duplicate_contest(source, serializer, owner):
    """Create the contest of a validated `ContestSerializer`, owned by `owner`, with the sections of `source`."""
    contest = serializer.save()
    ContestPerson.objects.create(contest=contest, person=owner, contest_role=ContestPerson.ContestRole.CONTEST_OWNER)
    for section in Section.objects.filter(contest=source):
        _copy_section(section, contest_id=contest.id)
