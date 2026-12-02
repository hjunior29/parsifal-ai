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
        cls.review = ReviewFactory(sources=[cls.scopus])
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
