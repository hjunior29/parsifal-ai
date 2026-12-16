from django.test import Client

from parsifal.api.tests.base import ApiTestCase
from parsifal.apps.accounts import agents
from parsifal.apps.accounts.models import ApiToken
from parsifal.apps.reviews.models import Article, Review, StudyDecision
from parsifal.apps.reviews.tests.factories import ArticleFactory, ReviewFactory


class TestAgentsApi(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.created = agents.create_key(self.author, name="laptop", agent_name="Claude")
        self.as_agent = Client(headers={"Authorization": f"Bearer {self.created.raw_key}"})

    def test_me_says_whom_the_agent_acts_for(self):
        me = self.api("get", "/me", client=self.as_agent).json()
        self.assertEqual(
            ("agent-claude", "Claude", self.author.username), (me["username"], me["agent_name"], me["acts_for"])
        )
        mine = self.api("get", "/me").json()
        self.assertEqual((None, None), (mine["agent_name"], mine["acts_for"]))

    def test_agents_are_listed_for_the_owner_and_its_agents(self):
        for client in (self.client, self.as_agent):
            listed = self.api("get", "/agents", client=client).json()
            self.assertEqual(["agent-claude"], [agent["username"] for agent in listed])
            self.assertEqual(1, listed[0]["active_keys"])
            self.assertNotIn("key", listed[0])
        self.assertEqual([], self.api("get", "/agents", client=self.client_for(self.outsider)).json())

    def test_keys_and_agents_cannot_be_created_through_the_api(self):
        for client in (self.client, self.as_agent):
            for path in ("/tokens", "/agents", self.review_path("/agents")):
                self.assertIn(self.api("post", path, {"name": "Child"}, client=client).status_code, (404, 405), path)
        self.assertEqual(1, ApiToken.objects.filter(user=self.created.agent.user).count())

    def test_the_agent_works_on_every_review_of_its_owner_and_is_attributed(self):
        other = ReviewFactory(author=self.author)
        foreign = ReviewFactory()
        listed = {row["id"] for row in self.api("get", "/reviews", client=self.as_agent).json()["items"]}
        self.assertEqual({self.review.pk, other.pk}, listed)
        self.assertEqual(404, self.api("get", f"/reviews/{foreign.pk}", client=self.as_agent).status_code)

        article = ArticleFactory(review=self.review, source=self.source)
        response = self.api(
            "post", self.review_path("/decisions"), {"ids": [article.pk], "status": "A"}, client=self.as_agent
        )
        self.assertEqual(200, response.status_code, response.content)
        self.assertEqual(self.created.agent.user, StudyDecision.objects.get().user)
        self.assertEqual(Article.UNCLASSIFIED, Article.objects.get(pk=article.pk).status)
        members = [m["username"] for m in self.api("get", self.review_path("/members"), client=self.as_agent).json()]
        self.assertIn("agent-claude", members)

    def test_the_agent_creates_and_deletes_reviews_in_its_owners_name(self):
        response = self.api("post", "/reviews", {"title": "By Claude"}, client=self.as_agent)
        self.assertEqual(201, response.status_code, response.content)
        review = Review.objects.get(pk=response.json()["id"])
        self.assertEqual(self.author, review.author)
        self.assertEqual(204, self.api("delete", f"/reviews/{review.pk}", client=self.as_agent).status_code)
        self.assertFalse(Review.objects.filter(pk=review.pk).exists())

    def test_a_deactivated_agent_is_locked_out(self):
        agents.deactivate(self.author, self.created.agent.pk)
        self.assertEqual(401, self.api("get", "/me", client=self.as_agent).status_code)
