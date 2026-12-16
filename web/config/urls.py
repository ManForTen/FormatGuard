from django.contrib.auth import views as auth
from django.urls import path
from web.portal import views

urlpatterns = [
    path("login/", auth.LoginView.as_view(template_name="login.html"), name="login"),
    path("logout/", auth.LogoutView.as_view(), name="logout"),
    path("", views.dashboard, name="dashboard"),
    path("checks/", views.checks, name="checks"),
    path("events/", views.journal, name="journal"),
    path("storage/", views.storage_page, name="storage"),
    path("rules/", views.rules_page, name="rules"),
    path("ui-api/dashboard/", views.dashboard_data),
    path("ui-api/health/", views.health_data),
    path("ui-api/upload/", views.upload),
    path("ui-api/demo/<str:scenario>/", views.demo),
    path("ui-api/submissions/", views.submissions),
    path("ui-api/submissions/<uuid:submission_id>/", views.submission_detail),
    path("ui-api/events/", views.events),
    path("ui-api/objects/", views.objects),
    path("ui-api/rules/", views.rules),
]
