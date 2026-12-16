from django.test import Client

from parsifal.api.tests.base import API, ApiTestCase
from parsifal.apps.accounts.models import ApiToken
from parsifal.apps.authentication.tests.factories import UserFactory
from parsifal.apps.reviews.tests.factories import ArticleFactory, SourceFactory


class TestAuthentication(ApiTestCase):
    def test_missing_or_invalid_token(self):
        anonymous = Client()
        self.assertEqual(401, anonymous.get(f"{API}/me").status_code)
        bad = Client(headers={"Authorization": "Bearer pfl_not-a-real-token"})
        self.assertEqual(401, bad.get(f"{API}/me").status_code)

    def test_token_identifies_user_and_records_use(self):
        response = self.api("get", "/me")
        self.assertEqual(200, response.status_code)
        self.assertEqual(self.author.username, response.json()["username"])
        token = self.author.api_tokens.get()
        self.assertIsNotNone(token.last_used_at)

    def test_revoked_token_is_rejected(self):
        self.author.api_tokens.get().revoke()
        self.assertEqual(401, self.api("get", "/me").status_code)

    def test_inactive_user_is_rejected(self):
        self.author.is_active = False
        self.author.save()
        self.assertEqual(401, self.api("get", "/me").status_code)

    def test_session_authentication_works(self):
        session_client = Client()
        session_client.force_login(self.co_author)
        response = session_client.get(f"{API}/me")
        self.assertEqual(200, response.status_code)
        self.assertEqual(self.co_author.username, response.json()["username"])

    def test_openapi_schema_lists_unique_operation_ids(self):
        response = Client().get(f"{API}/openapi.json")
        self.assertEqual(200, response.status_code)
        operation_ids = [
            operation["operationId"] for methods in response.json()["paths"].values() for operation in methods.values()
        ]
        self.assertGreater(len(operation_ids), 70)
        self.assertEqual(len(operation_ids), len(set(operation_ids)))


class TestTokens(ApiTestCase):
    def test_list_but_never_create_revoke_or_delete_through_the_api(self):
        tokens = self.api("get", "/tokens").json()
        self.assertEqual(1, len(tokens))
        self.assertNotIn("key", tokens[0])
        token_id = tokens[0]["id"]
        # Keys are managed only in the browser (Settings → API keys): a key cannot make or remove keys.
        self.assertEqual(405, self.api("post", "/tokens", {"name": "Claude Code"}).status_code)
        self.assertIn(self.api("post", f"/tokens/{token_id}/revoke").status_code, (404, 405))
        self.assertIn(self.api("delete", f"/tokens/{token_id}").status_code, (404, 405))
        self.assertEqual(1, ApiToken.objects.active().filter(user=self.author).count())


class TestUsers(ApiTestCase):
    def test_admin_only(self):
        self.assertEqual(403, self.api("get", "/users").status_code)
        self.assertEqual(403, self.api("post", "/users", {"username": "x", "email": "x@example.com"}).status_code)

    def test_admin_creates_user(self):
        admin = self.client_for(self.admin)
        response = self.api(
            "post", "/users", {"username": "newbie", "email": "new@example.com", "password": "S3cret!!"}, client=admin
        )
        self.assertEqual(201, response.status_code)
        self.assertEqual("newbie", response.json()["username"])
        with self.subTest(msg="reserved or non-ascii usernames are rejected"):
            for name in ("admin", "docs", "joão"):
                response = self.api("post", "/users", {"username": name, "email": f"{name}@example.com"}, client=admin)
                self.assertEqual(422, response.status_code, name)
        with self.subTest(msg="duplicate username conflicts"):
            response = self.api("post", "/users", {"username": "NEWBIE", "email": "other@example.com"}, client=admin)
            self.assertEqual(409, response.status_code)
        with self.subTest(msg="list includes the new user"):
            usernames = [u["username"] for u in self.api("get", "/users", client=admin).json()]
            self.assertIn("newbie", usernames)
            UserFactory()  # unrelated user still listed
            self.assertGreater(len(self.api("get", "/users", client=admin).json()), len(usernames))


class TestMeUpdate(ApiTestCase):
    def test_update_profile_fields(self):
        response = self.api("patch", "/me", {"first_name": " Ada ", "last_name": "Lovelace"})
        self.assertEqual(200, response.status_code)
        self.assertEqual(
            ("Ada", "Lovelace", self.author.email),
            tuple(response.json()[k] for k in ("first_name", "last_name", "email")),
        )

        with self.subTest(msg="e-mail is validated and must be unique"):
            self.assertEqual(422, self.api("patch", "/me", {"email": "not-an-email"}).status_code)
            self.assertEqual(409, self.api("patch", "/me", {"email": self.co_author.email.upper()}).status_code)
            response = self.api("patch", "/me", {"email": "ada@example.org"})
            self.assertEqual("ada@example.org", response.json()["email"])

        with self.subTest(msg="too long names are rejected"):
            self.assertEqual(422, self.api("patch", "/me", {"first_name": "x" * 151}).status_code)

        self.author.refresh_from_db()
        self.assertEqual(
            ("Ada", "Lovelace", "ada@example.org"), (self.author.first_name, self.author.last_name, self.author.email)
        )


class TestLibraryAccess(ApiTestCase):
    PROXY = "ez99.periodicos.capes.gov.br"

    def test_set_show_remove_and_the_studies_access_url(self):
        article = ArticleFactory(review=self.review, source=self.source, doi="10.1109/X.1", url="")
        article_path = self.review_path(f"/articles/{article.pk}")
        self.assertEqual(
            {"configured": False, "proxy": None, "label": None, "updated_at": None},
            self.api("get", "/integrations/library-access").json(),
        )
        self.assertIsNone(self.api("get", article_path).json()["access_url"])

        address = f"https://ieeexplore-ieee-org.{self.PROXY}/document/1234567"
        response = self.api("put", "/integrations/library-access", {"address": address})
        self.assertEqual(200, response.status_code, response.content)
        self.assertEqual(
            (True, self.PROXY, "Via CAPES"), tuple(response.json()[k] for k in ("configured", "proxy", "label"))
        )
        expected = f"https://doi-org.{self.PROXY}/10.1109/X.1"
        self.assertEqual(expected, self.api("get", article_path).json()["access_url"])
        listed = self.api("get", self.review_path("/articles")).json()["items"]
        self.assertEqual([expected], [item["access_url"] for item in listed])
        # Each user's own: a co-author without one gets none.
        co_author = self.client_for(self.co_author)
        self.assertIsNone(self.api("get", article_path, client=co_author).json()["access_url"])

        response = self.api("put", "/integrations/library-access", {"address": "https://www.periodicos.capes.gov.br"})
        self.assertEqual(422, response.status_code)
        self.assertIn("the CAPES portal itself", response.content.decode())

        self.assertEqual(204, self.api("delete", "/integrations/library-access").status_code)
        self.assertFalse(self.api("get", "/integrations/library-access").json()["configured"])
        self.assertIsNone(self.api("get", article_path).json()["access_url"])

    def test_the_sources_access_url(self):
        scopus = SourceFactory(name="Scopus", url="http://www.scopus.com")
        self.review.sources.add(scopus)
        sources_path = self.review_path("/sources")
        listed = {item["name"]: item["access_url"] for item in self.api("get", sources_path).json()}
        self.assertIsNone(listed["Scopus"])

        self.api("put", "/integrations/library-access", {"address": self.PROXY})
        listed = {item["name"]: item["access_url"] for item in self.api("get", sources_path).json()}
        self.assertEqual(f"https://www-scopus-com.{self.PROXY}/", listed["Scopus"])
        self.assertIsNone(listed[self.source.name])  # an address with hyphens cannot go through it


class TestStudyColumns(ApiTestCase):
    def test_the_columns_of_the_study_list(self):
        me = self.api("get", "/me").json()
        self.assertEqual("star", me["study_columns"][0])
        response = self.api("patch", "/me", {"study_columns": ["title", "status"]})
        self.assertEqual(200, response.status_code, response.content)
        self.assertEqual(["title", "status"], response.json()["study_columns"])
        self.assertEqual(422, self.api("patch", "/me", {"study_columns": ["nope"]}).status_code)
        self.assertEqual(["title", "status"], self.api("get", "/me").json()["study_columns"])

    def test_theme(self):
        self.assertEqual("system", self.api("get", "/me").json()["theme"])
        self.assertEqual("dark", self.api("patch", "/me", {"theme": "dark"}).json()["theme"])
        refused = self.api("patch", "/me", {"theme": "blue"})
        self.assertEqual((422, "theme"), (refused.status_code, refused.json()["field"]))
        self.assertEqual("dark", self.api("get", "/me").json()["theme"])
