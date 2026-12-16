from django.test import TestCase
from django.urls import reverse

from parsifal.apps.accounts import agents
from parsifal.apps.authentication.tests.factories import UserFactory
from parsifal.apps.reviews.models import Article, StudyDecision
from parsifal.apps.reviews.tests.factories import ArticleFactory, ReviewFactory, SourceFactory
from parsifal.utils.test import login_redirect_url


class TestManageAccessView(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.author = UserFactory()
        cls.co_author = UserFactory()
        cls.other = UserFactory(username="newbie")
        cls.source = SourceFactory()
        cls.review = ReviewFactory(author=cls.author, co_authors=[cls.co_author], sources=[cls.source])
        cls.url = reverse("manage_access", args=(cls.author.username, cls.review.name))

    def test_login_required(self):
        self.assertRedirects(self.client.get(self.url), login_redirect_url(self.url))

    def test_main_author_required(self):
        self.client.force_login(self.co_author)
        self.assertEqual(403, self.client.get(self.url).status_code)

    def test_lists_the_people_and_the_main_authors_agents_with_what_they_recorded_here(self):
        agent_user = agents.create_key(self.author, name="k", agent_name="Claude").agent.user
        agents.create_key(self.other, name="k", agent_name="Not mine")
        article = ArticleFactory(review=self.review, source=self.source)
        StudyDecision.objects.create(review=self.review, article=article, user=agent_user, status=Article.REJECTED)
        self.client.force_login(self.author)
        response = self.client.get(self.url)
        self.assertEqual(200, response.status_code)
        self.assertContains(response, self.co_author.username)
        self.assertContains(response, "Main author")
        self.assertContains(response, "agent-claude")
        self.assertContains(response, "1 decisions")
        self.assertNotContains(response, "Not mine")
        self.assertContains(response, reverse("settings:tokens"))

    def test_nothing_to_change_here(self):
        self.client.force_login(self.author)
        response = self.client.post(self.url, {"action": "create_agent", "name": "x"})
        self.assertEqual(405, response.status_code)
        self.assertFalse(self.review.is_author_or_coauthor(self.other))
