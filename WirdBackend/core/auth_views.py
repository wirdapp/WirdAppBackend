import core.serializers  # noqa: F401 (auth_kit reads AUTH_KIT['USER_SERIALIZER'] on import, so this has to be loaded first)
from auth_kit.social.views import SocialLoginView as AuthKitSocialLoginView
from auth_kit.views import LoginView as AuthKitLoginView

from core.signals import update_person_geo


class RecordLoginGeoMixin:
    """auth_kit's JWT login never calls django's `login()`, so `user_logged_in` does not fire for API logins.
    The geo update is called directly rather than sending the signal, which would also start updating `last_login`."""

    def perform_login(self, serializer):
        response = super().perform_login(serializer)
        user = serializer.validated_data['user']
        update_person_geo(sender=user.__class__, request=self.request, user=user)
        return response


class LoginView(RecordLoginGeoMixin, AuthKitLoginView):
    pass


class SocialLoginView(RecordLoginGeoMixin, AuthKitSocialLoginView):
    pass
