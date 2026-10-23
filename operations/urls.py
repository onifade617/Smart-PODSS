from django.urls import path

from . import views

app_name = "operations"

urlpatterns = [
    path("", views.home, name="home"),
    path("dashboard/", views.dashboard, name="dashboard"),
    path("forecast/run/", views.run_forecast, name="run_forecast"),
    path("forecast/<int:pk>/", views.forecast_detail, name="forecast_detail"),
    path("recommendations/", views.recommendation_list, name="recommendation_list"),
    path("recommendations/<int:pk>/", views.recommendation_detail, name="recommendation_detail"),
    path("vessels/", views.vessel_list, name="vessel_list"),
    path("cargo/", views.cargo_list, name="cargo_list"),
    path("appointments/", views.appointment_list, name="appointment_list"),
    path("kpis/", views.kpi_view, name="kpis"),
    path("data-quality/", views.data_quality_view, name="data_quality"),
    path("ingest/", views.ingest, name="ingest"),
    path("ingest/template/<str:dataset>.csv", views.ingest_template, name="ingest_template"),
    path("audit/", views.audit_log, name="audit_log"),
    path("about/", views.about, name="about"),
    path("access-requests/", views.access_request_list, name="access_request_list"),
    path("access-requests/<int:pk>/", views.access_request_review, name="access_request_review"),
]
