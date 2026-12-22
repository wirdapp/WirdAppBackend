"""auth_kit and allauth hooks recording the sign-up country of social accounts and the login IP (audit only)."""
import core.serializers  # noqa: F401 (auth_kit reads AUTH_KIT['USER_SERIALIZER'] on import, load it first)
from allauth.socialaccount.adapter import DefaultSocialAccountAdapter
from auth_kit.social.views import SocialLoginView as AuthKitSocialLoginView
from auth_kit.views import LoginView as AuthKitLoginView

from core import geo
from core.models import Person


class SocialAccountAdapter(DefaultSocialAccountAdapter):
    def populate_user(self, request, sociallogin, data):
        # only saved for a new account: for an existing one allauth replaces this object with the stored person
        user = super().populate_user(request, sociallogin, data)
        geo.set_signup_geo(user, request)
        return user


class RecordLoginIPMixin:
    def perform_login(self, serializer):
        response = super().perform_login(serializer)
        user = serializer.validated_data['user']
        Person.objects.filter(pk=user.pk).update(last_login_ip=geo.get_client_ip(self.request))
        return response


class LoginView(RecordLoginIPMixin, AuthKitLoginView):
    pass


class SocialLoginView(RecordLoginIPMixin, AuthKitSocialLoginView):
    pass
