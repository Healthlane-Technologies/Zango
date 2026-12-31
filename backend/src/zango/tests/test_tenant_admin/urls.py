from django.contrib import admin
from django.urls import include, path


# What existing projects have in urls_tenants.py.
urlpatterns = [
    path("admin/", admin.site.urls),
    path("", include("zango.config.urls_tenants")),
]
