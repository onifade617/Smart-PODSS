from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import include, path

from operations import views as ops_views
from operations.forms import PodssAuthenticationForm

admin.site.site_header = "Smart PODSS administration"
admin.site.site_title = "Smart PODSS"

urlpatterns = [
    path("admin/", admin.site.urls),
    path("accounts/login/", auth_views.LoginView.as_view(authentication_form=PodssAuthenticationForm), name="login"),
    path("accounts/logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("accounts/signup/", ops_views.signup, name="signup"),
    path("accounts/signup/done/", ops_views.signup_done, name="signup_done"),
    path("", include("operations.urls")),
]
