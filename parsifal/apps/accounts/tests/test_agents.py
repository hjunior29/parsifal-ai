from django.contrib.auth.models import User
from django.test import TestCase

from parsifal.apps.accounts import agents
from parsifal.apps.accounts.models import Agent, ApiToken, principal
from parsifal.apps.authentication.tests.factories import UserFactory
from parsifal.apps.core.exceptions import NotFound, PermissionDenied, ValidationError
from parsifal.apps.reviews.models import Article, DataExtraction, QualityAssessment, StudyDecision
from parsifal.apps.reviews.services import reviews
from parsifal.apps.reviews.tests.factories import (
    ArticleFactory,
    DataExtractionFieldFactory,
    QualityAnswerFactory,
    QualityQuestionFactory,
    ReviewFactory,
    SourceFactory,
)


class TestAgents(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = UserFactory()
        cls.source = SourceFactory()
        cls.review = ReviewFactory(author=cls.owner, sources=[cls.source])

    def create(self, name="Screening bot"):
        return agents.create_key(self.owner, name="laptop", agent_name=name)

    def test_a_new_agent_is_an_account_of_its_own_with_a_key(self):
        created = self.create()
        user = created.agent.user
        self.assertEqual(("agent-screening-bot", "Screening bot"), (user.username, created.agent.name))
        self.assertFalse(user.has_usable_password())
        self.assertEqual(user, ApiToken.objects.authenticate(created.raw_key))
        self.assertEqual([created.agent], agents.list_agents(self.owner))
        self.assertEqual(self.owner, principal(user))
        self.assertEqual(self.owner, principal(self.owner))

    def test_a_key_of_myself_acts_as_the_owner(self):
        created = agents.create_key(self.owner, name="scripts")
        self.assertIsNone(created.agent)
        self.assertEqual(self.owner, ApiToken.objects.authenticate(created.raw_key))
        self.assertFalse(Agent.objects.exists())

    def test_one_more_key_for_an_agent(self):
        first = self.create()
        second = agents.create_key(self.owner, name="server", agent_id=first.agent.pk)
        self.assertEqual(first.agent, second.agent)
        self.assertEqual(2, first.agent.user.api_tokens.active().count())
        self.assertEqual(1, Agent.objects.count())

    def test_usernames_are_unique_and_valid(self):
        first, second = self.create("Bot"), self.create("Bot")
        self.assertEqual(("agent-bot", "agent-bot-2"), (first.agent.user.username, second.agent.user.username))
        self.assertEqual("agent-bot-3", self.create("bot").agent.user.username)
        self.assertEqual("agent", self.create("???").agent.user.username)

    def test_names_are_required_and_limited(self):
        for name in ("   ", "x" * 51):
            with self.subTest(name=name), self.assertRaises(ValidationError):
                self.create(name)
        with self.assertRaises(ValidationError):
            agents.create_key(self.owner, name=" ", agent_name="Bot")

    def test_an_agent_works_on_every_review_of_its_owner_as_the_owner(self):
        agent_user = self.create().agent.user
        second = ReviewFactory(author=self.owner)
        foreign = ReviewFactory()
        for review in (self.review, second):
            self.assertTrue(review.is_author_or_coauthor(agent_user))
            self.assertTrue(review.is_owned_by(agent_user))
            reviews.require_owner(review, agent_user)
            self.assertIn(agent_user, review.members())
        self.assertFalse(foreign.is_author_or_coauthor(agent_user))
        with self.assertRaises(PermissionDenied):
            reviews.require_owner(foreign, agent_user)

    def test_a_review_an_agent_creates_is_its_owners(self):
        agent_user = self.create().agent.user
        review = reviews.create_review(actor=agent_user, title="Made by an agent")
        self.assertEqual(self.owner, review.author)
        self.assertEqual(agent_user, review.events.get().actor)

    def test_agents_of_others_are_not_found(self):
        foreign = agents.create_key(UserFactory(), name="k", agent_name="Theirs")
        for call in (
            lambda: agents.deactivate(self.owner, foreign.agent.pk),
            lambda: agents.delete_agent(self.owner, foreign.agent.pk),
            lambda: agents.create_key(self.owner, name="k", agent_id=foreign.agent.pk),
            lambda: agents.get_key(self.owner, foreign.token.pk),
        ):
            with self.assertRaises(NotFound):
                call()
        self.assertTrue(User.objects.filter(pk=foreign.agent.user_id).exists())

    def test_deactivate_revokes_the_keys_and_keeps_the_records(self):
        created = self.create()
        user = created.agent.user
        article = ArticleFactory(review=self.review, source=self.source)
        StudyDecision.objects.create(review=self.review, article=article, user=user, status=Article.REJECTED)
        agents.deactivate(self.owner, created.agent.pk)
        user.refresh_from_db()
        self.assertFalse(user.is_active)
        self.assertIsNone(ApiToken.objects.authenticate(created.raw_key))
        self.assertTrue(StudyDecision.objects.filter(user=user).exists())
        self.assertNotIn(user, self.review.members())
        with self.subTest(msg="a new key activates it again"):
            renewed = agents.create_key(self.owner, name="again", agent_id=created.agent.pk)
            self.assertEqual(user, ApiToken.objects.authenticate(renewed.raw_key))
        with self.subTest(msg="activate alone keeps the old keys revoked"):
            agents.deactivate(self.owner, created.agent.pk)
            agents.activate(self.owner, created.agent.pk)
            self.assertIsNone(ApiToken.objects.authenticate(renewed.raw_key))

    def test_delete_removes_account_keys_and_everything_recorded_in_every_review(self):
        created = self.create()
        user = created.agent.user
        other_review = ReviewFactory(author=self.owner, sources=[self.source])
        article = ArticleFactory(review=self.review, source=self.source, created_by=user)
        other_article = ArticleFactory(review=other_review, source=self.source)
        kept = StudyDecision.objects.create(
            review=self.review, article=article, user=self.owner, status=Article.ACCEPTED
        )
        StudyDecision.objects.create(review=self.review, article=article, user=user, status=Article.REJECTED)
        StudyDecision.objects.create(review=other_review, article=other_article, user=user, status=Article.REJECTED)
        question, answer = QualityQuestionFactory(review=self.review), QualityAnswerFactory(review=self.review)
        QualityAssessment.objects.create(user=user, article=article, question=question, answer=answer)
        field = DataExtractionFieldFactory(review=self.review)
        DataExtraction.objects.create(user=user, article=article, field=field, value="x")

        stats = agents.stats(created.agent)
        self.assertEqual(
            {"decisions": 2, "quality_assessments": 1, "data_extractions": 1, "active_keys": 1},
            {key: stats[key] for key in ("decisions", "quality_assessments", "data_extractions", "active_keys")},
        )
        self.assertEqual(
            {
                self.review.pk: {
                    "title": self.review.title,
                    "decisions": 1,
                    "quality_assessments": 1,
                    "data_extractions": 1,
                },
                other_review.pk: {
                    "title": other_review.title,
                    "decisions": 1,
                    "quality_assessments": 0,
                    "data_extractions": 0,
                },
            },
            stats["reviews"],
        )
        deleted = agents.delete_agent(self.owner, created.agent.pk)

        self.assertEqual(2, deleted["decisions"])
        self.assertFalse(User.objects.filter(pk=user.pk).exists())
        self.assertFalse(Agent.objects.exists())
        self.assertIsNone(ApiToken.objects.authenticate(created.raw_key))
        self.assertEqual([kept], list(StudyDecision.objects.all()))
        self.assertFalse(QualityAssessment.objects.exists())
        self.assertFalse(DataExtraction.objects.exists())
        article.refresh_from_db()
        self.assertIsNone(article.created_by)

    def test_deleting_a_review_keeps_the_agents_deleting_the_owner_deletes_them(self):
        created = self.create()
        self.review.delete()
        self.assertTrue(User.objects.filter(pk=created.agent.user_id).exists())
        self.owner.delete()
        self.assertFalse(User.objects.filter(pk=created.agent.user_id).exists())
