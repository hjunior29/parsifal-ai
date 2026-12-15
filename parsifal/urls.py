from django.apps import apps
from django.conf import settings
from django.contrib import admin
from django.contrib.sitemaps.views import sitemap
from django.urls import include, path
from django.views.generic import RedirectView, TemplateView

from parsifal.api.api import api
from parsifal.apps.authentication import views as auth_views
from parsifal.apps.core import views as core_views
from parsifal.apps.core.sitemaps import StaticSitemap
from parsifal.apps.reviews import views as reviews_views
from parsifal.apps.reviews.conducting import views as reviews_conducting_views
from parsifal.apps.reviews.planning import views as reviews_planning_views
from parsifal.apps.reviews.reporting import views as reviews_reporting_views
from parsifal.apps.reviews.settings import views as reviews_settings_views

sitemaps = {
    "static": StaticSitemap(),
}

urlpatterns = [
    path("", core_views.home, name="home"),
    path("", include("django.contrib.auth.urls")),
    path("login/success/", core_views.LoginRedirectView.as_view(), name="login_redirect"),
    path("signup/", auth_views.SignUpView.as_view(), name="signup"),
    path("signin/", RedirectView.as_view(pattern_name="login"), name="signin"),
    path("about/", TemplateView.as_view(template_name="core/about.html"), name="about"),
    path("reviews/", include("parsifal.apps.reviews.urls", namespace="reviews")),
    path("library/", include("parsifal.apps.library.urls", namespace="library")),
    path("docs/", include("parsifal.apps.docs.urls", namespace="docs")),
    path("settings/", include("parsifal.apps.accounts.urls", namespace="settings")),
    path("admin/", admin.site.urls),
    path("api/v1/", api.urls),
    path("sitemap.xml", sitemap, {"sitemaps": sitemaps}, name="sitemap"),
    path("robots.txt", TemplateView.as_view(template_name="robots.txt", content_type="text/plain")),
    # Review URLs
    path("<str:username>/<str:review_name>/", reviews_views.review, name="review"),
    path("<str:username>/<str:review_name>/history/", reviews_views.review_history, name="review_history"),
    path("<str:username>/<str:review_name>/settings/", reviews_settings_views.settings, name="settings"),
    path(
        "<str:username>/<str:review_name>/settings/access/",
        reviews_settings_views.ManageAccessView.as_view(),
        name="manage_access",
    ),
    path(
        "<str:username>/<str:review_name>/settings/codes/",
        reviews_settings_views.ReviewCodesView.as_view(),
        name="review_codes",
    ),
    path(
        "<str:username>/<str:review_name>/settings/backups/",
        reviews_settings_views.ReviewBackupsView.as_view(),
        name="review_backups",
    ),
    path(
        "<str:username>/<str:review_name>/settings/backups/<int:backup_id>/download/",
        reviews_settings_views.DownloadReviewBackupView.as_view(),
        name="download_review_backup",
    ),
    path(
        "<str:username>/<str:review_name>/settings/delete/",
        reviews_settings_views.DeleteReviewView.as_view(),
        name="delete_review",
    ),
    path(
        "<str:username>/<str:review_name>/settings/reset-selection/",
        reviews_settings_views.ResetSelectionView.as_view(),
        name="reset_selection",
    ),
    # Planning Phase
    path("<str:username>/<str:review_name>/planning/", reviews_planning_views.planning, name="planning"),
    path("<str:username>/<str:review_name>/planning/protocol/", reviews_planning_views.protocol, name="protocol"),
    path(
        "<str:username>/<str:review_name>/planning/quality/",
        reviews_planning_views.quality_assessment_checklist,
        name="quality_assessment_checklist",
    ),
    path(
        "<str:username>/<str:review_name>/planning/extraction/",
        reviews_planning_views.data_extraction_form,
        name="data_extraction_form",
    ),
    path(
        "<str:username>/<str:review_name>/planning/rapid/",
        reviews_planning_views.rapid_review_checklist,
        name="rapid_review_checklist",
    ),
    # Conducting Phase
    path("<str:username>/<str:review_name>/conducting/", reviews_conducting_views.conducting, name="conducting"),
    path(
        "<str:username>/<str:review_name>/conducting/search/",
        reviews_conducting_views.search_studies,
        name="search_studies",
    ),
    path(
        "<str:username>/<str:review_name>/conducting/import/",
        reviews_conducting_views.import_studies,
        name="import_studies",
    ),
    path(
        "<str:username>/<str:review_name>/conducting/studies/",
        reviews_conducting_views.study_selection,
        name="study_selection",
    ),
    path(
        "<str:username>/<str:review_name>/conducting/snowballing/",
        reviews_conducting_views.snowballing,
        name="snowballing",
    ),
    path(
        "<str:username>/<str:review_name>/conducting/quality/",
        reviews_conducting_views.quality_assessment,
        name="quality_assessment",
    ),
    path(
        "<str:username>/<str:review_name>/conducting/extraction/",
        reviews_conducting_views.data_extraction,
        name="data_extraction",
    ),
    path(
        "<str:username>/<str:review_name>/conducting/analysis/",
        reviews_conducting_views.data_analysis,
        name="data_analysis",
    ),
    # Reporting Phase
    path(
        "<str:username>/<str:review_name>/reporting/",
        reviews_reporting_views.reporting,
        name="reporting",
    ),
    path(
        "<str:username>/<str:review_name>/reporting/threats/",
        reviews_reporting_views.threats_to_validity,
        name="threats_to_validity",
    ),
    path(
        "<str:username>/<str:review_name>/reporting/manuscripts/",
        reviews_reporting_views.manuscripts_page,
        name="manuscripts",
    ),
    path(
        "<str:username>/<str:review_name>/reporting/export/",
        reviews_reporting_views.export,
        name="export",
    ),
    path("<str:username>/", reviews_views.reviews, name="reviews"),
]

if settings.DEBUG:

    if apps.is_installed("debug_toolbar"):
        import debug_toolbar

        urlpatterns = [path("__debug__/", include(debug_toolbar.urls))] + urlpatterns

    if apps.is_installed("silk"):

        urlpatterns = [path("__silk__/", include("silk.urls"))] + urlpatterns


# MEDIA_ROOT is not served: nothing public is uploaded since profile pictures were removed, and the studies' full
# texts are kept apart and read through a view that checks the reader is a member of the review.
