import uuid

from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.exceptions import ValidationError
from rest_polymorphic.serializers import PolymorphicSerializer

from core import util_methods
from core.serializers import PersonSerializer
from core.util_classes import ContestFilteredPrimaryKeyRelatedField, DynamicFieldsCategorySerializer
from .models import *


class AutoSetContestSerializer(serializers.ModelSerializer):
    def to_internal_value(self, data):
        data = data.copy()
        contest = util_methods.get_current_contest(self.context['request'])
        data["contest"] = contest.id
        return super().to_internal_value(data)


class SectionSerializer(DynamicFieldsCategorySerializer, AutoSetContestSerializer):
    class Meta:
        model = Section
        fields = "__all__"


class ContestCriterionSerializer(DynamicFieldsCategorySerializer, AutoSetContestSerializer):
    section = ContestFilteredPrimaryKeyRelatedField(queryset=Section.objects, write_only=True)
    section_info = SectionSerializer(source="section", fields=["id", "label", "position"], read_only=True)
    maximum_possible_points = serializers.ReadOnlyField()

    class Meta:
        model = ContestCriterion
        exclude = ['polymorphic_ctype']


class NumberCriterionSerializer(ContestCriterionSerializer):
    class Meta(ContestCriterionSerializer.Meta):
        model = NumberCriterion


class CheckboxCriterionSerializer(ContestCriterionSerializer):
    class Meta(ContestCriterionSerializer.Meta):
        model = CheckboxCriterion


MIN_OPTIONS, MAX_OPTIONS = 2, 12
MAX_OPTION_LABEL_LENGTH = 500  # production has existing labels up to 284 characters
MAX_OPTION_ID_LENGTH = 200  # the member records store the chosen ids in CharField(max_length=200)
MAX_OPTION_POINTS = 1000


def normalize_options(options):
    """Validate the options of a radio/multi checkbox criterion and return them in their stored shape:
    {"id", "label", "is_correct"[, "points"]}. Unknown keys are dropped and missing ids are generated.
    The options are in EXPLICIT mode when any of them has `points` (then all of them must, and `is_correct` is
    derived as points > 0), otherwise in LEGACY mode (`is_correct` is taken from the request)."""
    if not isinstance(options, list) or not MIN_OPTIONS <= len(options) <= MAX_OPTIONS:
        raise ValidationError(gettext("options must be a list of %(min)d to %(max)d items")
                              % {"min": MIN_OPTIONS, "max": MAX_OPTIONS})
    explicit = any(isinstance(option, dict) and option.get("points") is not None for option in options)
    errors, normalized, seen_ids = [], [], set()
    for number, option in enumerate(options, start=1):
        prefix = gettext("Option %(number)d: ") % {"number": number}
        if not isinstance(option, dict):
            errors.append(prefix + gettext("must be an object"))
            continue
        label = option.get("label")
        if not isinstance(label, str) or not label.strip():
            errors.append(prefix + gettext("label is required"))
        elif len(label.strip()) > MAX_OPTION_LABEL_LENGTH:
            errors.append(prefix + gettext("label must be at most %(max)d characters")
                          % {"max": MAX_OPTION_LABEL_LENGTH})
        option_id = option.get("id")
        if option_id in (None, ""):
            option_id = str(uuid.uuid4())
        elif not isinstance(option_id, str) or len(option_id) > MAX_OPTION_ID_LENGTH:
            errors.append(prefix + gettext("id must be a string of at most %(max)d characters")
                          % {"max": MAX_OPTION_ID_LENGTH})
        elif option_id in seen_ids:
            errors.append(prefix + gettext("id is duplicated"))
        else:
            seen_ids.add(option_id)
        clean = {"id": option_id, "label": label.strip() if isinstance(label, str) else label}
        if explicit:
            points = option.get("points")
            if points is None:
                errors.append(prefix + gettext("points is required when any option has points"))
            elif isinstance(points, bool) or not isinstance(points, int) or abs(points) > MAX_OPTION_POINTS:
                errors.append(prefix + gettext("points must be an integer between %(min)d and %(max)d")
                              % {"min": -MAX_OPTION_POINTS, "max": MAX_OPTION_POINTS})
            else:
                clean["is_correct"] = points > 0
                clean["points"] = points
        else:
            clean["is_correct"] = option.get("is_correct", False)
            if not isinstance(clean["is_correct"], bool):
                errors.append(prefix + gettext("is_correct must be true or false"))
        normalized.append(clean)
    if not errors and not any(option["is_correct"] for option in normalized):
        errors.append(gettext("at least one option must have points greater than 0") if explicit
                      else gettext("at least one option must be correct"))
    if errors:
        raise ValidationError(errors)
    return normalized


class OptionsCriterionSerializer(ContestCriterionSerializer):
    multiple_choice = False

    def validate_options(self, options):
        return normalize_options(options)

    def validate(self, attrs):
        # In EXPLICIT mode the criterion's `points` is always its maximum, whatever the request says
        options = attrs.get("options", getattr(self.instance, "options", None))
        if options and has_option_points(options) and ("options" in attrs or "points" in attrs):
            attrs["points"] = explicit_max_points(options, self.multiple_choice)
        return super().validate(attrs)


class MultiCheckboxCriterionSerializer(OptionsCriterionSerializer):
    multiple_choice = True

    class Meta(ContestCriterionSerializer.Meta):
        model = MultiCheckboxCriterion


class RadioCriterionSerializer(OptionsCriterionSerializer):
    class Meta(ContestCriterionSerializer.Meta):
        model = RadioCriterion


class UserInputCriterionSerializer(ContestCriterionSerializer):
    class Meta(ContestCriterionSerializer.Meta):
        model = UserInputCriterion


class ContestPolymorphicCriterionSerializer(PolymorphicSerializer):
    model_serializer_mapping = {
        NumberCriterion: NumberCriterionSerializer,
        CheckboxCriterion: CheckboxCriterionSerializer,
        MultiCheckboxCriterion: MultiCheckboxCriterionSerializer,
        RadioCriterion: RadioCriterionSerializer,
        UserInputCriterion: UserInputCriterionSerializer
    }


class ContestPersonSerializer(AutoSetContestSerializer):
    person = serializers.PrimaryKeyRelatedField(queryset=Person.objects, write_only=True)
    person_info = PersonSerializer(source="person", read_only=True,
                                   fields=["id", "username", "first_name", "last_name"])
    username = serializers.CharField(write_only=True, required=False)

    class Meta:
        model = ContestPerson
        fields = '__all__'
        extra_kwargs = {'contest': {'write_only': True}}

    def validate_contest_role(self, role):
        user_role = util_methods.get_current_user_contest_role(self.context["request"])
        if user_role >= role:
            raise ValidationError(gettext("you can't use this role of this user"))
        return role

    def to_internal_value(self, data):
        data = data.copy()
        username = data.pop("username", "")
        if username:
            person = get_object_or_404(Person, username=username).pk
            data["person"] = person
        return super().to_internal_value(data)


class GroupSerializer(AutoSetContestSerializer):
    class Meta:
        model = Group
        fields = '__all__'


class ContestPersonGroupSerializer(serializers.ModelSerializer):
    contest_person = ContestFilteredPrimaryKeyRelatedField(queryset=ContestPerson.objects, write_only=True)
    group = ContestFilteredPrimaryKeyRelatedField(write_only=True, queryset=Group.objects)
    person = PersonSerializer(read_only=True, source="contest_person.person",
                              fields=["id", "username", "first_name", "last_name"])
    username = serializers.CharField(required=False, write_only=True)

    class Meta:
        model = ContestPersonGroup
        fields = '__all__'

    def validate(self, attr):
        user_to_add_role = attr["contest_person"].contest_role
        current_user_role = util_methods.get_current_user_contest_role(self.context['request'])
        if ContestPersonGroup.objects.filter(contest_person=attr["contest_person"], group=attr["group"]).exists():
            raise ValidationError({"contest_person": gettext("member already in group")})
        if attr["group_role"] == 1 and current_user_role > 1:
            raise ValidationError({"contest_person": gettext("only super admins can assign group admins")})
        if attr["group_role"] == 1 and user_to_add_role != 2:
            raise ValidationError({"contest_person": gettext("only admins are allowed to become group admins")})
        if attr["group_role"] == 2 and user_to_add_role not in [3, 4]:
            raise ValidationError({"contest_person": gettext("only members are allowed to become group members")})
        return attr

    def to_internal_value(self, data):
        data = data.copy()
        data["group"] = self.context.get("group_id")
        username = data.pop("username", None)
        if username and username[0].strip() != '':
            person_id = get_object_or_404(ContestPerson, person__username=username).id
            data["contest_person"] = person_id
        return super().to_internal_value(data)


class ExportJobSerializer(serializers.ModelSerializer):
    group_id = ContestFilteredPrimaryKeyRelatedField(
        queryset=Group.objects, required=False, allow_null=True, source='group'
    )
    member_ids = serializers.ListField(
        child=serializers.CharField(), required=False, allow_null=True, allow_empty=False
    )
    all_members = serializers.BooleanField(required=False, default=False)

    class Meta:
        model = ExportJob
        fields = '__all__'
        read_only_fields = ['id', 'created_at', 'status', 'serialized_data', 'group', 'contest', 'requester']

    def validate(self, attrs):
        start_date = attrs.get('start_date')
        end_date = attrs.get('end_date')
        group = attrs.get('group')
        member_ids = attrs.get('member_ids')
        all_members = attrs.get('all_members', False)

        if start_date > end_date:
            raise ValidationError(gettext("validation_start_date_after_end_date"))

        if (end_date - start_date).days > 31:
            raise ValidationError(gettext("validation_date_range_exceeds_31_days"))

        contest = self.context['contest']
        if start_date < contest.start_date or end_date > contest.end_date:
            raise ValidationError(
                gettext("validation_dates_outside_contest_range")
                % {
                    'start': contest.start_date,
                    'end': contest.end_date
                }
            )

        has_group = group is not None
        has_member_ids = member_ids is not None and len(member_ids) > 0

        selections = sum([has_group, has_member_ids, all_members])

        if selections == 0:
            raise ValidationError(gettext("validation_selection_required"))

        if selections > 1:
            raise ValidationError(gettext("validation_multiple_selections_not_allowed"))

        # Convert UUIDs to strings so JSONField stores/queries them correctly
        if attrs.get('member_ids'):
            attrs['member_ids'] = [str(uid) for uid in attrs['member_ids']]

        return attrs

