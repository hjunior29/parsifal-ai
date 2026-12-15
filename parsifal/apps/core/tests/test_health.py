from unittest import mock

from django.test import TestCase, override_settings


class TestHealthCheck(TestCase):
    def test_ok_with_the_database(self):
        response = self.client.get("/health")
        self.assertEqual(200, response.status_code)
        self.assertEqual(b"ok\n", response.content)

    @override_settings(ALLOWED_HOSTS=["parsifal.example.org"], SECURE_SSL_REDIRECT=True)
    def test_answers_an_internal_host_over_http(self):
        response = self.client.get("/health", HTTP_HOST="172.19.0.10:8000")
        self.assertEqual(200, response.status_code)

    @override_settings(ALLOWED_HOSTS=["parsifal.example.org"])
    def test_other_paths_still_check_the_host(self):
        response = self.client.get("/login/", HTTP_HOST="172.19.0.10:8000")
        self.assertEqual(400, response.status_code)

    def test_database_down(self):
        with mock.patch("parsifal.apps.core.middleware.connection.cursor", side_effect=Exception("down")):
            response = self.client.get("/health")
        self.assertEqual(503, response.status_code)
