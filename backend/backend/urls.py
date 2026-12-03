from django.contrib import admin
from django.urls import path, include, re_path
from django.views.static import serve
from django.conf import settings
from django.conf.urls.static import static
from django.http import JsonResponse
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

def health_check(request):
    return JsonResponse({"status": "ok", "message": "Backend is awake and healthy"})

urlpatterns = [
    # Health checks for UptimeRobot / ping monitors
    path("", health_check, name="root_health"),
    path("health/", health_check, name="health"),
    path("api/health/", health_check, name="api_health"),

    path('admin/', admin.site.urls),

    # JWT endpoints (SimpleJWT)
    path("api/auth/login/", TokenObtainPairView.as_view(), name="token_obtain_pair"),
    path("api/auth/refresh/", TokenRefreshView.as_view(), name="token_refresh"),

    # App API
    path("api/", include("employees.urls")),
    path("api/", include("recruitment.urls")),
]


# Uploaded images/documents (needed outside DEBUG so Render/production can serve /media/)
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
else:
    urlpatterns += [
        re_path(
            r'^media/(?P<path>.*)$',
            serve,
            {'document_root': settings.MEDIA_ROOT},
        ),
    ]
