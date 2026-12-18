from django.urls import path

from apps.accounts.views import SignInView, SignOutView
from apps.acquisitions import views as acquisition_views
from apps.core import views
from apps.inspections import views as inspection_views
from apps.references import views as reference_views

urlpatterns = [
    path("", views.home, name="home"),
    path("accounts/login/", SignInView.as_view(), name="login"),
    path("accounts/logout/", SignOutView.as_view(), name="logout"),
    path("inspection-setup/", reference_views.setup, name="setup"),
    path("inspection-setup/projects/", reference_views.project_create, name="project_create"),
    path("inspection-setup/projects/<uuid:project_id>/state/", reference_views.project_state, name="project_state"),
    path("inspection-setup/devices/", reference_views.device_create, name="device_create"),
    path("inspection-setup/devices/<uuid:device_id>/state/", reference_views.device_state, name="device_state"),
    path("inspection-setup/generate/", reference_views.generate, name="reference_generate"),
    path("inspection-setup/drafts/<uuid:draft_id>/", reference_views.draft_detail, name="reference_draft"),
    path("inspection-setup/drafts/<uuid:draft_id>/status/", reference_views.draft_status, name="draft_status"),
    path("inspection-setup/drafts/<uuid:draft_id>/review/", reference_views.review_save, name="review_save"),
    path("inspection-setup/drafts/<uuid:draft_id>/action/", reference_views.draft_action, name="draft_action"),
    path("inspection-setup/drafts/<uuid:draft_id>/image/<str:variant>/", reference_views.draft_image,
         name="draft_image"),
    path("inspection-setup/references/<uuid:reference_id>/", reference_views.reference_detail,
         name="reference_detail"),
    path("inspection-setup/references/<uuid:reference_id>/action/", reference_views.reference_action,
         name="reference_action"),
    path("inspection-setup/references/<uuid:reference_id>/image/<str:variant>/", reference_views.reference_image,
         name="reference_image"),
    path("inspection/", inspection_views.home, name="inspection"),
    path("inspection/workspaces/", inspection_views.workspace_create, name="panel_workspace_create"),
    path("inspection/workspaces/<uuid:workspace_id>/", inspection_views.workspace_detail, name="panel_workspace"),
    path("inspection/workspaces/<uuid:workspace_id>/action/", inspection_views.workspace_action,
         name="panel_workspace_action"),
    path("inspection/workspaces/<uuid:workspace_id>/images/<uuid:prepared_id>/", inspection_views.prepared_image,
         name="panel_prepared_image"),
    path("inspection/panels/<uuid:panel_id>/", inspection_views.panel_progress, name="panel_progress"),
    path("inspection/panels/<uuid:panel_id>/status/", inspection_views.panel_status, name="panel_status"),
    path("inspection/panels/<uuid:panel_id>/resume/", inspection_views.panel_resume, name="panel_resume"),
    path("inspection/panels/<uuid:panel_id>/devices/<uuid:device_id>/retry/", inspection_views.panel_retry,
         name="panel_retry"),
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
