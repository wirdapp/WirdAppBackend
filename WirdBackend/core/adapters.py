import logging
import smtplib

from allauth.account.adapter import DefaultAccountAdapter

logger = logging.getLogger(__name__)


class AccountAdapter(DefaultAccountAdapter):
    """
    An email that cannot be delivered (SMTP auth failure, server down, ...) must never turn the
    action that triggered it (sign-up, password reset, ...) into a 500: the account/token already
    exists at that point and the client can ask for the email again later.
    Only the delivery errors are swallowed (and logged without the address); rendering bugs still propagate.
    """

    def send_mail(self, template_prefix, email, context):
        try:
            super().send_mail(template_prefix, email, context)
        except (smtplib.SMTPException, OSError) as e:
            # Not logging the exception text/traceback: SMTP errors can embed the recipient address.
            logger.error("Could not deliver email %r (%s, smtp_code=%s); continuing without it.",
                         template_prefix, type(e).__name__, getattr(e, 'smtp_code', None))
