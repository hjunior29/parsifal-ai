from django.db import connection
from django.http import HttpResponse


class HealthCheckMiddleware:
    """
    Answer GET /health before anything else. Health checkers (Fly.io, Docker) call the machine over plain HTTP with an
    internal address as Host: past this point ALLOWED_HOSTS would refuse them and the HTTPS redirect would send a 301.
    The answer says whether the database responds, and nothing else.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path_info != "/health":
            return self.get_response(request)
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
        except Exception:
            return HttpResponse("database unavailable\n", status=503, content_type="text/plain")
        return HttpResponse("ok\n", content_type="text/plain")
