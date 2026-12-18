from django.urls import path

from apps.accounts.views import SignInView, SignOutView
from apps.acquisitions import views as acquisition_views
from apps.core import views

urlpatterns = [
    path("", views.home, name="home"),
    path("accounts/login/", SignInView.as_view(), name="login"),
    path("accounts/logout/", SignOutView.as_view(), name="logout"),
    path("inspection-setup/", views.page_views["setup"], name="setup"),
    path("inspection/", views.page_views["inspection"], name="inspection"),
    path("inspection-results/", views.page_views["results"], name="results"),
    path("inspection-history/", views.page_views["history"], name="history"),
    path("image-acquisitions/<str:purpose>/upload/", acquisition_views.upload, name="acquisition_upload"),
    path("image-acquisitions/<uuid:ident>/prepare/", acquisition_views.prepare, name="acquisition_prepare"),
    path("image-acquisitions/<uuid:ident>/<str:variant>/", acquisition_views.image,
         name="acquisition_image"),
    path("health/live/", views.live, name="health_live"),
    path("health/ready/", views.ready, name="health_ready"),
]

handler400 = "apps.core.views.bad_request"
handler403 = "apps.core.views.forbidden"
handler404 = "apps.core.views.not_found"
handler500 = "apps.core.views.server_error"
