from django.test import TestCase
from django.urls import reverse

from parsifal.apps.accounts import agents
from parsifal.apps.accounts.models import Agent, ApiToken
from parsifal.apps.authentication.tests.factories import UserFactory
from parsifal.utils.test import login_redirect_url


class TestApiTokenModel(TestCase):
    def test_create_authenticate_revoke(self):
        user = UserFactory()
        token, raw_key = ApiToken.create_for(user, "CLI")
        with self.subTest(msg="raw key never stored"):
            self.assertTrue(raw_key.startswith("pfl_"))
            self.assertNotEqual(raw_key, token.key_hash)
            self.assertEqual(raw_key[:12], token.prefix)
        with self.subTest(msg="authenticate"):
            self.assertEqual(user, ApiToken.objects.authenticate(raw_key))
            self.assertIsNone(ApiToken.objects.authenticate("pfl_wrong"))
            self.assertIsNone(ApiToken.objects.authenticate(""))
            self.assertIsNone(ApiToken.objects.authenticate(None))
        with self.subTest(msg="revoke"):
            token.revoke()
            self.assertFalse(token.is_active)
            self.assertIsNone(ApiToken.objects.authenticate(raw_key))


class TestApiKeyViews(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = UserFactory()
        cls.other = UserFactory()
        cls.url = reverse("settings:tokens")

    def setUp(self):
        self.client.force_login(self.user)

    def test_login_required(self):
        self.client.logout()
        self.assertRedirects(self.client.get(self.url), login_redirect_url(self.url))

    def test_a_key_for_a_new_agent_is_shown_once(self):
        response = self.client.post(self.url, {"holder": "new", "agent_name": "Claude", "name": "laptop"})
        self.assertEqual(200, response.status_code)
        created = response.context["created"]
        self.assertContains(response, created.raw_key)
        self.assertContains(response, "Copy this key now")
        agent = Agent.objects.get()
        self.assertEqual(("Claude", self.user), (agent.name, agent.owner))
        self.assertEqual(agent.user, ApiToken.objects.authenticate(created.raw_key))
        with self.subTest(msg="not shown again; the agent is listed with its key"):
            response = self.client.get(self.url)
            self.assertNotContains(response, created.raw_key)
            self.assertContains(response, "agent-claude")
            self.assertContains(response, "laptop")
        with self.subTest(msg="one more key for the same agent"):
            response = self.client.post(self.url, {"holder": str(agent.pk), "name": "server"})
            self.assertEqual(agent.user, ApiToken.objects.authenticate(response.context["created"].raw_key))
            self.assertEqual(1, Agent.objects.count())

    def test_a_key_of_myself(self):
        response = self.client.post(self.url, {"holder": "me", "name": "scripts"})
        self.assertEqual(self.user, ApiToken.objects.authenticate(response.context["created"].raw_key))
        self.assertFalse(Agent.objects.exists())

    def test_required_fields(self):
        response = self.client.post(self.url, {"holder": "new", "agent_name": "", "name": "k"})
        self.assertContains(response, "Give the agent a name.")
        response = self.client.post(self.url, {"holder": "me", "name": ""})
        self.assertContains(response, "This field is required.")
        response = self.client.post(self.url, {"holder": "999", "name": "k"})
        self.assertContains(response, "Select a valid choice")
        self.assertFalse(ApiToken.objects.exists())

    def test_revoke_and_delete_keys_never_someone_elses(self):
        token, _ = ApiToken.create_for(self.user, "mine")
        agent_key = agents.create_key(self.user, name="agent key", agent_name="Codex").token
        other_token, _ = ApiToken.create_for(self.other, "x")
        foreign_agent_key = agents.create_key(self.other, name="y", agent_name="Theirs").token
        for foreign in (other_token, foreign_agent_key):
            self.assertEqual(404, self.client.post(reverse("settings:token_revoke", args=(foreign.pk,))).status_code)
            self.assertEqual(404, self.client.post(reverse("settings:token_delete", args=(foreign.pk,))).status_code)
        with self.subTest(msg="an active key cannot be deleted"):
            response = self.client.post(reverse("settings:token_delete", args=(token.pk,)), follow=True)
            self.assertContains(response, "before deleting it")
            self.assertTrue(ApiToken.objects.filter(pk=token.pk).exists())
        for key in (token, agent_key):
            response = self.client.post(reverse("settings:token_revoke", args=(key.pk,)), follow=True)
            self.assertContains(response, "was revoked")
            response = self.client.post(reverse("settings:token_delete", args=(key.pk,)), follow=True)
            self.assertContains(response, "was deleted")
            self.assertFalse(ApiToken.objects.filter(pk=key.pk).exists())

    def test_deactivate_activate_and_delete_an_agent(self):
        created = agents.create_key(self.user, name="k", agent_name="Claude")
        url = reverse("settings:agent_action", args=(created.agent.pk,))
        response = self.client.post(url, {"action": "deactivate"}, follow=True)
        self.assertContains(response, "was deactivated")
        self.assertIsNone(ApiToken.objects.authenticate(created.raw_key))
        response = self.client.post(url, {"action": "activate"}, follow=True)
        self.assertContains(response, "is active again")
        response = self.client.post(url, {"action": "delete"}, follow=True)
        self.assertContains(response, "everything it recorded were deleted")
        self.assertFalse(Agent.objects.exists())
        with self.subTest(msg="someone else's agent"):
            foreign = agents.create_key(self.other, name="k", agent_name="Theirs").agent
            url = reverse("settings:agent_action", args=(foreign.pk,))
            response = self.client.post(url, {"action": "delete"}, follow=True)
            self.assertContains(response, "not found")
            self.assertTrue(Agent.objects.filter(pk=foreign.pk).exists())
