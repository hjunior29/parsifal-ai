import datetime

from django.test import TestCase

from parsifal.apps.core.exceptions import Conflict, NotFound, ValidationError
from parsifal.apps.core.tests.files import TemporaryFilesMixin
from parsifal.apps.reviews.models import Article, ReviewEvent, SearchSession, SnowballCollection, StudyDecision
from parsifal.apps.reviews.services import analytics, progress, review_backups, reviews, snowballing
from parsifal.apps.reviews.tests.factories import ArticleFactory, ReviewFactory, SourceFactory

REFERENCES = """
@article{known_doi, title={Something else entirely}, doi={10.1/SEEN}, year={2019}}
@article{known_title, title={An {Already} Examined Study}, year={2018}}
@article{other_version, title={An already examined study}, doi={10.1/journal}, year={2021}}
@inproceedings{new_one, title={A new candidate}, doi={https://doi.org/10.1/new}, year={2020}}
@article{new_twice, title={A New Candidate}, year={2020}}
@misc{no_doi, title={Another candidate}, year={2017}}
"""


def included(review, source, title):
    article = ArticleFactory(review=review, source=source, title=title, status="A")
    StudyDecision.objects.create(
        review=review, article=article, user=review.author, stage=StudyDecision.FULL_TEXT, status="A"
    )
    return article


class SnowballingTestCase(TestCase):
    """A review searched in Scopus, with one study included at the full text, the seed."""

    @classmethod
    def setUpTestData(cls):
        cls.scopus = SourceFactory(name="Scopus")
        cls.review = ReviewFactory(sources=[cls.scopus], snowballing=True)
        cls.author = cls.review.author
        cls.seed = included(cls.review, cls.scopus, "The seed")
        ArticleFactory(review=cls.review, source=cls.scopus, title="Rejected", doi="10.1/seen", status="R")
        cls.examined = ArticleFactory(
            review=cls.review, source=cls.scopus, title="An already examined study", doi="10.1/conference"
        )

    def collect(self, content=REFERENCES, direction="backward", seed=None, **kwargs):
        return snowballing.import_collection(
            review=self.review,
            seed_id=(seed or self.seed).pk,
            direction=direction,
            tool=kwargs.pop("tool", "Scopus"),
            content=content,
            actor=self.author,
            **kwargs,
        )


class TestImport(SnowballingTestCase):
    def test_the_new_entries_become_studies_of_the_snowballing_source(self):
        collection, result = self.collect(collected_at="2026-11-30")
        self.assertEqual(
            ("backward", 1, "Scopus", datetime.date(2026, 11, 30), 6, 3),
            (
                collection.direction,
                collection.iteration,
                collection.tool,
                collection.collected_at,
                collection.entries,
                collection.already_in_review,
            ),
        )
        self.assertEqual((3, 0), (result.imported, result.failed))
        self.assertEqual(
            ["A new candidate", "An already examined study", "Another candidate"],
            sorted(article.title for article in result.articles),
        )
        source = snowballing.sources(self.review).get()
        self.assertEqual("Snowballing", source.name)
        for article in result.articles:
            self.assertEqual(
                (Article.UNCLASSIFIED, source, collection, source.pk, self.author),
                (
                    article.status,
                    article.source,
                    article.snowball_collection,
                    article.found_via.source_id,
                    article.created_by,
                ),
            )
        event = self.review.events.get(subject="snowball_collection")
        self.assertEqual(
            "Imported 3 studies by backward snowballing from “The seed” (Scopus: 6 entries, 3 already in the review)",
            event.summary,
        )
        self.assertEqual(3, event.articles.count())

    def test_what_the_review_already_has_is_only_counted(self):
        """
        Any study of the review counts, whatever its status, by DOI or by title; the same title with another DOI is
        another publication, and an entry repeated in the file is counted once.
        """
        _collection, result = self.collect()
        by_title = {article.title: article for article in result.articles}
        self.assertEqual("10.1/journal", by_title["An already examined study"].doi)
        self.assertNotIn("Something else entirely", by_title)
        self.assertEqual("https://doi.org/10.1/new", by_title["A new candidate"].doi)
        collection, result = self.collect(direction="forward", tool="Google Scholar")
        self.assertEqual((0, 6), (result.imported, collection.already_in_review))

    def test_the_date_is_today_when_not_given_and_no_entries_when_the_tool_listed_none(self):
        collection, result = self.collect(content="", direction="forward")
        self.assertEqual((0, 0, datetime.date.today()), (collection.entries, result.imported, collection.collected_at))

    def test_the_next_iteration_starts_from_the_studies_it_included(self):
        first, result = self.collect()
        found = next(article for article in result.articles if article.title == "A new candidate")
        Article.objects.filter(pk=found.pk).update(status="A")
        with self.assertRaisesMessage(ValidationError, "is not included"):
            self.collect(seed=found)
        StudyDecision.objects.create(
            review=self.review, article=found, user=self.author, stage=StudyDecision.FULL_TEXT, status="A"
        )
        second, _result = self.collect("@article{x, title={Cited by the candidate}}", seed=found)
        self.assertEqual((1, 2), (first.iteration, second.iteration))

    def test_the_seed_and_the_fields(self):
        cases = (
            ({"seed": self.examined}, ValidationError, "is not included"),
            ({"direction": "sideways"}, ValidationError, "backward"),
            ({"tool": " "}, ValidationError, "tool is required"),
            ({"collected_at": "30/11/2026"}, ValidationError, "ISO date"),
        )
        for kwargs, error, message in cases:
            with self.subTest(**{key: str(value) for key, value in kwargs.items()}):
                with self.assertRaisesMessage(error, message):
                    self.collect(**kwargs)
        with self.assertRaises(NotFound):
            self.collect(seed=ArticleFactory())
        self.assertFalse(SnowballCollection.objects.exists())

    def test_the_source(self):
        manual = SourceFactory(name="By hand")
        self.review.sources.add(manual)
        with self.assertRaisesMessage(ValidationError, "is not searched by snowballing"):
            self.collect(source_id=manual.pk)
        self.collect(content="")  # creates "Snowballing"
        SearchSession.objects.create(review=self.review, source=manual, search_type=SearchSession.SNOWBALLING)
        with self.assertRaisesMessage(ValidationError, "several sources searched by snowballing"):
            self.collect(content="")
        _collection, result = self.collect("@article{x, title={Found by hand}}", source_id=manual.pk)
        self.assertEqual(manual, result.articles[0].source)


class TestDelete(SnowballingTestCase):
    def test_only_while_none_of_its_studies_was_screened(self):
        collection, result = self.collect()
        StudyDecision.objects.create(
            review=self.review, article=result.articles[0], user=self.author, status="R", stage="title_abstract"
        )
        with self.assertRaisesMessage(Conflict, "1 study of this collection has been screened already"):
            snowballing.delete_collection(review=self.review, collection_id=collection.pk)
        StudyDecision.objects.all().filter(article=result.articles[0]).delete()
        Article.objects.filter(pk=result.articles[1].pk).update(status="R")
        with self.assertRaises(Conflict):
            snowballing.delete_collection(review=self.review, collection_id=collection.pk)
        Article.objects.filter(pk=result.articles[1].pk).update(status="U")
        snowballing.delete_collection(review=self.review, collection_id=collection.pk, actor=self.author)
        self.assertFalse(Article.objects.filter(snowball_collection__isnull=False).exists())
        self.assertFalse(self.review.snowball_collections.exists())
        self.assertEqual(3, self.review.article_set.count())
        event = self.review.events.filter(action=ReviewEvent.REMOVED).get()
        self.assertEqual(
            "Deleted the backward snowballing collection of “The seed” (Scopus) and its 3 studies", event.summary
        )
        with self.assertRaises(NotFound):
            snowballing.delete_collection(review=self.review, collection_id=collection.pk)


class TestOverview(SnowballingTestCase):
    def test_the_iterations_their_seeds_and_what_they_found(self):
        self.assertEqual(
            [(1, ["The seed"], 0, 0)],
            [
                (it["iteration"], [row["article"].title for row in it["seeds"]], it["collections"], it["studies"])
                for it in snowballing.overview(self.review)["iterations"]
            ],
        )
        backward, result = self.collect()
        forward, _result = self.collect(content="", direction="forward", tool="Google Scholar")
        candidate, rejected, pending = sorted(result.articles, key=lambda article: article.title)
        Article.objects.filter(pk=candidate.pk).update(status="A")
        StudyDecision.objects.create(
            review=self.review, article=candidate, user=self.author, stage=StudyDecision.FULL_TEXT, status="A"
        )
        Article.objects.filter(pk=rejected.pk).update(status="R")
        result = snowballing.overview(self.review)
        self.assertEqual(snowballing.sources(self.review).get().pk, result["source_id"])
        first, second = result["iterations"]
        self.assertEqual(
            (1, 2, 3, 1, 1, 1),
            tuple(first[key] for key in ("iteration", "collections", "studies", "included", "rejected", "pending")),
        )
        self.assertEqual([[backward, forward]], [row["collections"] for row in first["seeds"]])
        self.assertEqual(
            (2, ["A new candidate"], [True], 0),
            (
                second["iteration"],
                [row["article"].title for row in second["seeds"]],
                [row["included"] for row in second["seeds"]],
                second["studies"],
            ),
        )
        self.assertEqual((False, False), (first["ended"], second["ended"]))
        with self.subTest(msg="an iteration that collected both ways of every seed and included none ends it"):
            self.collect(content="", seed=candidate)
            self.assertFalse(snowballing.overview(self.review)["iterations"][1]["ended"])  # forward not collected
            self.collect(content="", seed=candidate, direction="forward")
            self.assertTrue(snowballing.overview(self.review)["iterations"][1]["ended"])
        with self.subTest(msg="a seed no longer included still shows its collections"):
            StudyDecision.objects.filter(article=self.seed).delete()
            row = snowballing.overview(self.review)["iterations"][0]["seeds"][0]
            self.assertEqual(("The seed", False), (row["article"].title, row["included"]))


class TestPrisma(SnowballingTestCase):
    def test_the_entries_are_the_records_identified_by_citation_searching(self):
        _collection, result = self.collect()
        self.collect(content="", direction="forward")
        title_round, full_text, waiting = sorted(result.articles, key=lambda article: article.title)
        Article.objects.filter(pk=title_round.pk).update(status="R")  # rejected by its title: never sought
        StudyDecision.objects.create(
            review=self.review, article=title_round, user=self.author, stage="title_abstract", status="R"
        )
        Article.objects.filter(pk=full_text.pk).update(status="A")
        StudyDecision.objects.create(
            review=self.review, article=full_text, user=self.author, stage=StudyDecision.FULL_TEXT, status="A"
        )
        other = analytics.prisma(self.review)["other_methods"]
        self.assertEqual([{"method": "Citation searching", "records": 6}], other["methods"])
        self.assertEqual(
            (6, 3, 0, 3, 1, 1, 1, 1),
            tuple(
                other[key]
                for key in (
                    "records",
                    "already_in_review",
                    "duplicates",
                    "screened",
                    "excluded",
                    "sought",
                    "assessed",
                    "included",
                )
            ),
        )
        self.assertEqual(waiting.title, "Another candidate")

    def test_a_collection_that_found_nothing_still_shows_the_method(self):
        self.collect(content="")
        other = analytics.prisma(self.review)["other_methods"]
        self.assertEqual((0, 0), (other["records"], other["screened"]))


class TestBackup(TemporaryFilesMixin, SnowballingTestCase):
    def test_the_collections_come_with_the_review(self):
        collection, _result = self.collect()
        backup = review_backups.create_backup(review=self.review, actor=self.author)
        with backup.file.open() as handle:
            copy = review_backups.import_review(actor=self.author, content=handle.read())
        copied = copy.snowball_collections.get()
        self.assertEqual(
            (copy.article_set.get(title="The seed"), "backward", 6, 3),
            (copied.seed, copied.direction, copied.entries, copied.already_in_review),
        )
        self.assertNotEqual(collection.pk, copied.pk)
        self.assertEqual(
            ["A new candidate", "An already examined study", "Another candidate"],
            sorted(copy.article_set.filter(snowball_collection=copied).values_list("title", flat=True)),
        )


class TestProtocol(SnowballingTestCase):
    """Planning decides whether the review has snowballing, in which directions and for how many iterations."""

    def update(self, **fields):
        return reviews.update_review(review=self.review, **fields)

    def test_off_no_collection(self):
        self.update(snowballing=False)
        with self.assertRaisesMessage(ValidationError, "Snowballing is not in the protocol"):
            self.collect(content="")
        self.assertFalse(snowballing.overview(self.review)["enabled"])

    def test_directions_and_iterations(self):
        self.update(snowballing_directions="backward", snowballing_iterations="1")
        with self.assertRaisesMessage(ValidationError, "backward only (the references)"):
            self.collect(content="", direction="forward")
        _collection, result = self.collect()
        found = next(article for article in result.articles if article.title == "A new candidate")
        Article.objects.filter(pk=found.pk).update(status="A")
        StudyDecision.objects.create(
            review=self.review, article=found, user=self.author, stage=StudyDecision.FULL_TEXT, status="A"
        )
        with self.assertRaisesMessage(ValidationError, "The protocol stops at iteration 1"):
            self.collect(content="", seed=found)
        result = snowballing.overview(self.review)
        self.assertEqual((["backward"], 1), (result["directions"], result["max_iterations"]))
        (iteration,) = result["iterations"]  # the second one is beyond the protocol's
        Article.objects.filter(snowball_collection__isnull=False).exclude(pk=found.pk).update(status="R")
        result = snowballing.overview(self.review)
        self.assertTrue(result["iterations"][0]["ended"])  # its last iteration, though it included a study

    def test_the_protocol_agrees_with_the_collections(self):
        self.collect(content="", direction="forward")
        self.collect(content="")
        cases = (
            ({"snowballing": False}, "before turning it off"),
            ({"snowballing_directions": "backward"}, "The review has forward collections"),
            (
                {"snowballing_iterations": 0, "snowballing_directions": "forward"},
                "The review has backward collections",
            ),
            ({"snowballing_iterations": "two"}, "a whole number from 1"),
            ({"snowballing_directions": "sideways"}, "snowballing_directions must be one of"),
        )
        for fields, message in cases:
            with self.subTest(**fields):
                with self.assertRaisesMessage(ValidationError, message):
                    self.update(**fields)
                self.review.refresh_from_db()  # nothing was saved
                self.assertEqual((True, "both"), (self.review.snowballing, self.review.snowballing_directions))
        self.assertEqual(None, self.update(snowballing_iterations=0).snowballing_iterations)
        self.assertEqual(3, self.update(snowballing_iterations=3).snowballing_iterations)
        change = self.review.events.filter(area=ReviewEvent.PLANNING).latest("pk")
        self.assertIn("snowballing iterations", change.summary.lower())

    def test_protocol_text(self):
        review = self.review
        self.assertEqual(
            "Backward and forward snowballing of the included studies, until an iteration includes no new study.",
            snowballing.protocol_text(review),
        )
        review = self.update(snowballing_directions="forward", snowballing_iterations=1)
        self.assertEqual(
            "Forward snowballing (the citations) of the included studies, for 1 iteration.",
            snowballing.protocol_text(review),
        )
        self.assertEqual("", snowballing.protocol_text(self.update(snowballing=False)))

    def test_progress_has_the_step_only_when_it_is_on(self):
        def step(review):
            steps = [s for phase in progress.progress(review)["phases"] for s in phase["steps"]]
            return next((s for s in steps if s["key"] == "snowballing"), None)

        self.collect(content="")
        found = step(self.review)
        self.assertEqual(
            (0.5, "1 of 2 collections made", "snowballing"), (found["done"], found["detail"], found["page"])
        )
        self.collect(content="", direction="forward")
        self.assertEqual(1.0, step(self.review)["done"])  # ended: nothing found
        self.assertIsNone(step(ReviewFactory()))
