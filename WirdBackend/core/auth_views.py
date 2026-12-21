import core.serializers  # noqa: F401 (auth_kit reads AUTH_KIT['USER_SERIALIZER'] on import, so this has to be loaded first)
from auth_kit.social.views import SocialLoginView as AuthKitSocialLoginView
from auth_kit.views import LoginView as AuthKitLoginView

from core.signals import update_last_login_ip, update_signup_geo


class RecordLoginIPMixin:
    """auth_kit's JWT login never calls django's `login()`, so `user_logged_in` does not fire for API logins.
    The receiver is called directly rather than sending the signal, which would also start updating `last_login`."""

    def perform_login(self, serializer):
        response = super().perform_login(serializer)
        user = serializer.validated_data['user']
        update_last_login_ip(sender=user.__class__, request=self.request, user=user)
        return response


class RecordSocialSignupMixin:
    """Sets the country of a social account that was just created. A login of an existing account does not."""

    def set_login_user(self, login):
        # runs after `login.lookup()` and before `login.save()`: only a brand new person has no database record yet
        self.is_social_signup = not login.is_existing
        super().set_login_user(login)

    def post_signup(self, login, attrs):
        super().post_signup(login, attrs)
        if self.is_social_signup:
            update_signup_geo(sender=login.user.__class__, request=self.context['request'], user=login.user)


class LoginView(RecordLoginIPMixin, AuthKitLoginView):
    pass


class SocialLoginView(RecordLoginIPMixin, AuthKitSocialLoginView):
    def get_serializer_class(self):
        serializer_class = super().get_serializer_class()
        return type(serializer_class.__name__, (RecordSocialSignupMixin, serializer_class),
                    {'__module__': serializer_class.__module__, '__doc__': serializer_class.__doc__})
