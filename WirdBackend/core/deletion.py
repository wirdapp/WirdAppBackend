from django.db import models


def NON_POLYMORPHIC_CASCADE(collector, field, sub_objs, using):
    """Cascade over plain base-model rows: polymorphic querysets return mixed child classes,
    which the deletion collector would group under the first row's class and leave child-table rows behind."""
    return models.CASCADE(collector, field, sub_objs.non_polymorphic(), using)


NON_POLYMORPHIC_CASCADE.lazy_sub_objs = True  # don't let Django evaluate the polymorphic queryset (N+1) before we swap it
