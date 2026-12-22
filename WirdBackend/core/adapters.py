import logging

from allauth.account.adapter import DefaultAccountAdapter

logger = logging.getLogger(__name__)


class AccountAdapter(DefaultAccountAdapter):
    def send_mail(self, template_prefix, email, context):
        # The account already exists by now, so a delivery failure must not turn the request into a 500.
        # SMTPException is an OSError. Only the type is logged: SMTP error text can contain the address.
        try:
            super().send_mail(template_prefix, email, context)
        except OSError as e:
            logger.error("Could not deliver email %r (%s)", template_prefix, type(e).__name__)
