from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from parsifal.apps.reviews.models import Article, StudyDecision
from parsifal.apps.reviews.services import snowballing
from parsifal.apps.reviews.tests.factories import ArticleFactory, ReviewFactory, SourceFactory


class TestSnowballingViews(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.scopus = SourceFactory(name="Scopus")
        cls.review = ReviewFactory(sources=[cls.scopus], snowballing=True)
        cls.seed = ArticleFactory(review=cls.review, source=cls.scopus, title="The seed", status="A", year="2024")
        StudyDecision.objects.create(
            review=cls.review, article=cls.seed, user=cls.review.author, stage=StudyDecision.FULL_TEXT, status="A"
        )

    def setUp(self):
        self.client.force_login(self.review.author)
        self.page = reverse("snowballing", args=(self.review.author.username, self.review.name))

    def collect(self, **data):
        data = {
            "review-id": self.review.pk,
            "seed-id": self.seed.pk,
            "direction": "backward",
            "tool": "Scopus",
            **data,
        }
        data.setdefault("collected-at", "2026-12-01")
        return self.client.post(reverse("reviews:conducting:import_snowball_collection"), data)

    def messages(self, response):
        return " ".join(str(message) for message in response.wsgi_request._messages)

    def test_the_page_offers_each_seed_both_directions(self):
        response = self.client.get(self.page)
        self.assertContains(response, "4. Snowballing")
        self.assertContains(response, "Iteration 1")
        self.assertContains(response, f'id="seed-{self.seed.pk}"')
        for direction in ("backward", "forward"):
            self.assertContains(
                response, f'data-seed-id="{self.seed.pk}" data-title="The seed" data-direction="{direction}"'
            )
        self.assertContains(response, "Nothing collected yet.")

    def test_import_a_file_then_none_listed(self):
        bib = SimpleUploadedFile("refs.bib", b"@article{a, title={Cited one}}\n@article{b, title={The seed}}")
        response = self.collect(bibtex=bib)
        self.assertRedirects(response, f"{self.page}#seed-{self.seed.pk}", fetch_redirect_response=False)
        self.assertIn(
            "2 entries from Scopus: 1 new study to screen, 1 already in the review.", self.messages(response)
        )
        cited = Article.objects.get(title="Cited one")
        self.assertEqual(("U", "backward"), (cited.status, cited.snowball_collection.direction))
        response = self.collect(direction="forward", tool="Google Scholar", **{"none-found": "on"})
        self.assertIn("Recorded that Google Scholar listed none.", self.messages(response))

        page = self.client.get(self.page)
        self.assertContains(page, "2 entries,")  # the backward collection
        self.assertContains(page, "none listed")
        self.assertContains(page, "Found 1 new study: 0 included, 0 rejected, 1 to decide.")
        source = snowballing.sources(self.review).get()
        self.assertContains(page, f"?source={source.pk}")

        window = self.client.get(
            reverse("reviews:conducting:study_window"), {"review-id": self.review.pk, "article-id": cited.pk}
        )
        self.assertContains(window, "backward snowballing, cited by “The seed” (iteration 1; Scopus, 2026-12-01)")
        details = self.client.get(
            reverse("reviews:conducting:article_details"), {"review-id": self.review.pk, "article-id": cited.pk}
        )
        self.assertContains(details, "Found by backward snowballing, cited by “The seed”")

    def test_no_file_or_a_study_not_included(self):
        self.assertIn("Choose the .bib file", self.messages(self.collect()))
        other = ArticleFactory(review=self.review, source=self.scopus, status="A")
        response = self.collect(**{"seed-id": other.pk, "none-found": "on"})
        self.assertIn("is not included", self.messages(response))
        self.assertFalse(self.review.snowball_collections.exists())
        url = reverse("reviews:conducting:import_snowball_collection")
        self.assertEqual(405, self.client.get(url, {"review-id": self.review.pk}).status_code)

    def test_delete_only_while_nothing_was_screened(self):
        self.collect(bibtex=SimpleUploadedFile("refs.bib", b"@article{a, title={Cited one}}"))
        collection = self.review.snowball_collections.get()
        delete = reverse("reviews:conducting:delete_snowball_collection")
        data = {"review-id": self.review.pk, "seed-id": self.seed.pk, "collection-id": collection.pk}
        Article.objects.filter(title="Cited one").update(status="R")
        self.assertIn("screened already", self.messages(self.client.post(delete, data)))
        Article.objects.filter(title="Cited one").update(status="U")
        response = self.client.post(delete, data)
        self.assertIn("Collection deleted", self.messages(response))
        self.assertFalse(Article.objects.filter(title="Cited one").exists())

    def test_another_reviews_member_cannot(self):
        self.client.force_login(ReviewFactory().author)
        self.assertEqual(404, self.client.get(self.page).status_code)
        self.assertEqual(403, self.collect(**{"none-found": "on"}).status_code)


class TestSnowballingInThePlanning(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.review = ReviewFactory()

    def setUp(self):
        self.client.force_login(self.review.author)
        args = (self.review.author.username, self.review.name)
        self.protocol = reverse("protocol", args=args)
        self.studies = reverse("study_selection", args=args)
        self.page = reverse("snowballing", args=args)

    def save(self, **data):
        data = {"review-id": self.review.pk, "snowballing-directions": "both", "snowballing-iterations": "", **data}
        return self.client.post(reverse("reviews:planning:save_snowballing"), data)

    def test_the_tab_shows_only_when_the_protocol_has_it(self):
        self.assertContains(self.client.get(self.protocol), 'id="snowballing-section"')
        self.assertNotContains(self.client.get(self.studies), "Snowballing</a>")
        self.assertContains(self.client.get(self.studies), "4. Quality Assessment")
        response = self.client.get(self.page)
        self.assertRedirects(response, f"{self.protocol}#snowballing-section", fetch_redirect_response=False)

        self.assertEqual(200, self.save(snowballing="on", **{"snowballing-iterations": "1"}).status_code)
        self.review.refresh_from_db()
        self.assertEqual(
            (True, "both", 1),
            (self.review.snowballing, self.review.snowballing_directions, self.review.snowballing_iterations),
        )
        studies = self.client.get(self.studies)
        self.assertContains(studies, "4. Snowballing")
        self.assertContains(studies, "5. Quality Assessment")
        page = self.client.get(self.page)
        self.assertContains(page, "The protocol has backward and forward,")
        self.assertContains(page, "for 1 iteration")

    def test_a_change_the_collections_do_not_allow_is_refused(self):
        self.save(snowballing="on", **{"snowballing-directions": "backward"})
        seed = ArticleFactory(review=self.review, status="A")
        StudyDecision.objects.create(
            review=self.review, article=seed, user=self.review.author, stage=StudyDecision.FULL_TEXT, status="A"
        )
        self.review.refresh_from_db()
        snowballing.import_collection(review=self.review, seed_id=seed.pk, direction="backward", tool="Scopus")
        response = self.save()  # off
        self.assertEqual(400, response.status_code)
        self.assertIn(b"before turning it off", response.content)
        self.review.refresh_from_db()
        self.assertTrue(self.review.snowballing)
