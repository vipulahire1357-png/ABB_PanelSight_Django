import logging

from django.contrib.auth import logout
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.views import LoginView, LogoutView
from django.db import OperationalError
from django.http import HttpResponse
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache

from common.security.permissions import permitted, role_for

from . import throttling

logger = logging.getLogger("panelsight.accounts")


class SignInForm(AuthenticationForm):
    error_messages = {
        "invalid_login": "The username or password is incorrect.",
        "inactive": "The username or password is incorrect.",
    }

    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        if not role_for(user):
            raise self.get_invalid_login_error()


@method_decorator(never_cache, name="dispatch")
class SignInView(LoginView):
    template_name = "accounts/login.html"
    authentication_form = SignInForm
    redirect_authenticated_user = True

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and not role_for(request.user):
            logout(request)
        return super().dispatch(request, *args, **kwargs)

    def get_success_url(self):
        # Django validates the host and scheme. Destination views enforce their own policy.
        return self.get_redirect_url() or reverse("home")

    def post(self, request, *args, **kwargs):
        self.keys = throttling.keys_for(request)
        try:
            wait = throttling.retry_after(self.keys)
            if wait:
                response = self.render_to_response(
                    self.get_context_data(form=self.authentication_form(request=request),
                                          throttled=True), status=429
                )
                response["Retry-After"] = str(wait)
                return response
            return super().post(request, *args, **kwargs)
        except OperationalError:
            logger.error("Sign-in storage unavailable")
            return HttpResponse("Sign-in is temporarily unavailable.", status=503)

    def form_invalid(self, form):
        throttling.record_failure(self.keys)
        return super().form_invalid(form)

    def form_valid(self, form):
        throttling.record_success(self.keys[0])
        logger.info("Sign-in successful for account %s", form.get_user().pk)
        return super().form_valid(form)


@method_decorator(never_cache, name="dispatch")
class SignOutView(LogoutView):
    def post(self, request, *args, **kwargs):
        if permitted(request.user, "inspection"):
            logger.info("Sign-out for account %s", request.user.pk)
        return super().post(request, *args, **kwargs)
