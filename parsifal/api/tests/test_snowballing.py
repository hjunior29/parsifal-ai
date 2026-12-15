from django.core.files.uploadedfile import SimpleUploadedFile

from parsifal.api.tests.base import ApiTestCase
from parsifal.apps.reviews.models import Review, StudyDecision
from parsifal.apps.reviews.tests.factories import ArticleFactory

BIBTEX = "@article{a, title={Cited one}, doi={10.1/a}}\n@article{b, title={The seed}}\n"


class TestSnowballingApi(ApiTestCase):
    def setUp(self):
        super().setUp()
        Review.objects.filter(pk=self.review.pk).update(snowballing=True)
        self.seed = ArticleFactory(review=self.review, source=self.source, title="The seed", status="A")
        StudyDecision.objects.create(
            review=self.review, article=self.seed, user=self.author, stage=StudyDecision.FULL_TEXT, status="A"
        )
        self.collections = self.review_path("/snowballing/collections")

    def test_collect_list_and_delete(self):
        payload = {"seed_id": self.seed.pk, "direction": "backward", "tool": "Scopus", "bibtex": BIBTEX}
        body = self.api("post", self.collections, {**payload, "collected_at": "2026-11-30"}).json()
        self.assertEqual(
            (1, 1, "backward", 1, "2026-11-30", 2, 1, 1, "The seed", self.author.username),
            (
                body["imported"],
                len(body["article_ids"]),
                body["collection"]["direction"],
                body["collection"]["iteration"],
                body["collection"]["collected_at"],
                body["collection"]["entries"],
                body["collection"]["already_in_review"],
                body["collection"]["studies"],
                body["collection"]["seed_title"],
                body["collection"]["created_by"],
            ),
        )
        study = self.api("get", self.review_path(f"/articles/{body['article_ids'][0]}")).json()
        self.assertEqual(("U", body["collection"]["id"]), (study["status"], study["snowball_collection_id"]))

        upload = SimpleUploadedFile("cites.bib", b"@article{c, title={Citing one}}", "application/x-bibtex")
        response = self.client.post(
            f"/api/v1{self.collections}/file",
            {"seed_id": self.seed.pk, "direction": "forward", "tool": "Google Scholar", "file": upload},
        )
        self.assertEqual(201, response.status_code, response.content)
        forward = response.json()["collection"]

        seeds = self.api("get", self.review_path("/snowballing/seeds")).json()
        (iteration,) = seeds["iterations"]
        self.assertEqual((1, 2, 2), (iteration["iteration"], iteration["collections"], iteration["studies"]))
        self.assertEqual(
            [("The seed", True, ["backward", "forward"])],
            [(s["title"], s["included"], [c["direction"] for c in s["collections"]]) for s in iteration["seeds"]],
        )
        listed = self.api("get", self.collections, QUERY_STRING="direction=forward").json()
        self.assertEqual([forward["id"]], [c["id"] for c in listed])

        prisma = self.api("get", self.review_path("/analytics/prisma")).json()["other_methods"]
        self.assertEqual((3, 1, 2), (prisma["records"], prisma["already_in_review"], prisma["screened"]))

        self.assertEqual(204, self.api("delete", f"{self.collections}/{forward['id']}").status_code)
        self.api("post", self.review_path("/articles/status"), {"ids": body["article_ids"], "status": "R"})
        self.assertEqual(409, self.api("delete", f"{self.collections}/{body['collection']['id']}").status_code)

    def test_errors(self):
        payload = {"seed_id": self.seed.pk, "direction": "backward", "tool": "Scopus"}
        not_included = ArticleFactory(review=self.review, source=self.source, status="A").pk
        for change, status in (
            ({"seed_id": not_included}, 422),
            ({"seed_id": ArticleFactory().pk}, 404),
            ({"direction": "up"}, 422),
            ({"collected_at": "yesterday"}, 422),
        ):
            with self.subTest(**change):
                self.assertEqual(status, self.api("post", self.collections, {**payload, **change}).status_code)
        self.assertEqual(201, self.api("post", self.collections, payload).status_code)  # the tool listed none
        self.assertEqual(
            404,
            self.api("get", self.review_path("/snowballing/seeds"), client=self.client_for(self.outsider)).status_code,
        )

    def test_the_protocol_decides(self):
        body = self.api(
            "patch",
            self.review_path(),
            {"snowballing_directions": "backward", "snowballing_iterations": 1},
        ).json()
        self.assertEqual(
            (True, "backward", 1),
            (body["snowballing"], body["snowballing_directions"], body["snowballing_iterations"]),
        )
        seeds = self.api("get", self.review_path("/snowballing/seeds")).json()
        self.assertEqual((True, ["backward"], 1), (seeds["enabled"], seeds["directions"], seeds["max_iterations"]))
        payload = {"seed_id": self.seed.pk, "direction": "forward", "tool": "Scopus"}
        self.assertEqual(422, self.api("post", self.collections, payload).status_code)
        self.assertIsNone(
            self.api("patch", self.review_path(), {"snowballing_iterations": 0}).json()["snowballing_iterations"]
        )
        self.assertFalse(self.api("patch", self.review_path(), {"snowballing": False}).json()["snowballing"])
        self.assertEqual(422, self.api("post", self.collections, {**payload, "direction": "backward"}).status_code)
