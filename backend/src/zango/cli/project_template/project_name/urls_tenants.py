from django.urls import include, path


urlpatterns = [
    path("", include("zango.config.urls_tenants")),
]
