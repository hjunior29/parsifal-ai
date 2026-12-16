import json
import re
from unittest import mock

from django.test import TestCase
from django.urls import reverse
from django.utils.html import escape

from parsifal.apps.accounts import agents
from parsifal.apps.accounts.models import Integration
from parsifal.apps.authentication.tests.factories import UserFactory
from parsifal.apps.core import jev
from parsifal.apps.reviews.models import Article, ScreeningRun, SelectionCriteria, StudyDecision
from parsifal.apps.reviews.services import ai_screening, screening_requests
from parsifal.apps.reviews.tests.factories import ArticleFactory, ReviewFactory, SourceFactory

MODELS = [
    {"name": "jev-1.13.0", "description": "Stable", "release_date": "2026-08-01"},
    {"name": "jev-1.14.0", "description": "Newest", "release_date": "2026-10-14"},
]

EXCLUDE = {
    "model": "jev-1.13.0",
    "answers": {"exclusion": {"type": "choice", "probabilities": {"E1": 0.96, "none": 0.04}}},
}


class AiScreeningViewsBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.source = SourceFactory()
        cls.review = ReviewFactory(sources=[cls.source], objective="Our objective & scope")
        cls.owner = cls.review.author
        cls.outsider = UserFactory()
        cls.criteria = SelectionCriteria.objects.create(
            review=cls.review, criteria_type="E", description="Not about <software> engineering"
        )
        cls.article = ArticleFactory(review=cls.review, source=cls.source, title="A study", abstract="Text")
        cls.bot = agents.create_key(cls.owner, name="Screener", agent_name="Screener").agent.user
        cls.form_url = reverse("reviews:conducting:ai_screening")
        cls.start_url = reverse("reviews:conducting:ai_screening_start")
        cls.step_url = reverse("reviews:conducting:ai_screening_step")
        cls.preview_url = reverse("reviews:conducting:ai_screening_preview")

    def setUp(self):
        self.client.force_login(self.owner)
        # The window asks Jev for its models when it opens: never reach the network in tests.
        patcher = mock.patch.object(jev, "list_models", return_value=MODELS)
        self.list_models = patcher.start()
        self.addCleanup(patcher.stop)

    def connect(self):
        Integration.objects.create(user=self.owner, provider=Integration.JEV, api_key="fake-key", model="jev-1.13.0")

    def start(self, **extra):
        data = {
            "review-id": self.review.pk,
            "reviewer-id": self.bot.pk,
            "model": "jev-1.13.0",
            "context-objective": "Edited",
            "threshold": "0.9",
            "source-id": "",
            "statuses": ["R", "U"],
        }
        data.update(extra)
        return self.client.post(self.start_url, {key: value for key, value in data.items() if value is not None})


class AiScreeningViewsTest(AiScreeningViewsBase):
    def test_button_on_the_all_sources_tab(self):
        response = self.client.get(
            reverse("reviews:conducting:source_articles"), {"review-id": self.review.pk, "source-id": "None"}
        )
        self.assertContains(response, "btn-ai-screening")
        self.assertContains(response, 'data-phase="exclusion"', html=False)
        self.assertContains(response, 'data-phase="inclusion"', html=False)
        self.assertContains(response, "Include with AI")
        self.assertContains(response, 'data-phase="screen"', html=False)
        self.assertContains(response, "Screen with AI")
        self.assertNotContains(response, "Retain with AI")
        self.assertNotContains(response, "Phase 1")
        self.assertContains(
            response, 'ai-header" data-order="ai_score"', html=False
        )  # the AI column, empty before any run
        self.assertContains(response, '<td class="text-right" data-score=""></td>', html=False)

    def test_asks_for_the_key_first(self):
        response = self.client.get(self.form_url, {"review-id": self.review.pk})
        self.assertContains(response, reverse("settings:integrations"))
        self.assertNotContains(response, "ai-screening-form")

    def test_the_main_authors_key_for_everyone_in_the_review(self):
        self.client.force_login(self.bot)  # an agent, with no key of its own
        response = self.client.get(self.form_url, {"review-id": self.review.pk})
        self.assertContains(response, "with the Jev API key of the review's main author")
        self.assertNotContains(response, reverse("settings:integrations"))  # not theirs to add
        self.assertNotContains(response, "ai-screening-form")
        self.connect()
        response = self.client.get(self.form_url, {"review-id": self.review.pk})
        self.assertContains(response, "ai-screening-form")
        self.assertContains(response, "The runs use the Jev key of the main author")
        self.list_models.assert_called_with("fake-key", quick=True)
        with mock.patch.object(jev, "evaluate", return_value=EXCLUDE) as evaluate:
            run = ScreeningRun.objects.get(pk=self.start(**{"reviewer-id": self.owner.pk}).json()["run"]["id"])
            self.client.post(self.step_url, {"review-id": self.review.pk, "run-id": run.pk})
        self.assertEqual(
            ("fake-key", self.owner, self.bot), (evaluate.call_args.args[0], run.reviewer, run.started_by)
        )

    def test_asks_for_exclusion_criteria_first(self):
        self.connect()
        empty = ReviewFactory(author=self.owner)
        response = self.client.get(self.form_url, {"review-id": empty.pk})
        self.assertContains(response, "The review has no exclusion criteria")

    def test_setup_window_is_prefilled_and_criteria_are_chosen(self):
        self.connect()
        response = self.client.get(self.form_url, {"review-id": self.review.pk})
        self.assertContains(response, 'id="ai-screening-form"')
        self.assertContains(response, "Our objective &amp; scope")
        self.assertContains(
            response,
            f'<input type="checkbox" name="criteria" value="{self.criteria.pk}" checked> <code>EC1</code> '
            "Not about &lt;software&gt; engineering",
            html=False,
        )
        self.assertContains(response, '<input type="hidden" name="criteria-sent" value="1">', html=False)
        self.assertNotContains(response, "Restore defaults")  # no run yet: these are the defaults
        self.assertNotContains(response, 'name="rescreen"')
        script = re.search(r'id="ai-screening-counts"[^>]*>(.*?)</script>', response.content.decode())
        counts = json.loads(script.group(1))
        unclassified = {"A": 0, "R": 0, "U": 1, "D": 0}
        self.assertEqual({"": unclassified, str(self.source.pk): unclassified}, counts)

        with self.subTest(msg="statuses to send: rejected and unclassified by default"):
            for code, checked in (("A", False), ("R", True), ("U", True), ("D", False)):
                self.assertContains(
                    response,
                    f'<input type="checkbox" name="statuses" value="{code}"{" checked" if checked else ""}>',
                    html=False,
                )
            self.assertContains(response, "js-ai-all-statuses")

        with self.subTest(msg="reviewers to choose from, none preselected before the first run"):
            self.assertContains(response, '<option value="">Choose the reviewer…</option>', html=True)
            self.assertContains(
                response,
                f'<option value="{self.bot.pk}">Screener ({self.bot.username}) · AI agent</option>',
                html=True,
            )
            self.assertContains(response, f"({self.owner.username}) · you")

        with self.subTest(msg="models listed by Jev when the window opens, the default selected"):
            self.list_models.assert_called_with("fake-key", quick=True)
            self.assertContains(
                response, '<option value="jev-1.13.0" selected>jev-1.13.0 — Stable · 2026-08-01</option>', html=True
            )
            self.assertContains(
                response, '<option value="jev-1.14.0">jev-1.14.0 — Newest · 2026-10-14</option>', html=True
            )

        with self.subTest(msg="Jev unreachable: a text field with the default model"):
            self.list_models.side_effect = jev.JevError("Could not reach Jev (Timeout).")
            response = self.client.get(self.form_url, {"review-id": self.review.pk})
            self.assertContains(
                response, 'name="model" id="ai-model" class="form-control input-sm" value="jev-1.13.0"'
            )
            self.assertContains(response, "Could not load the list of models from Jev")

    def test_members_only(self):
        self.client.force_login(self.outsider)
        self.assertEqual(403, self.client.get(self.form_url, {"review-id": self.review.pk}).status_code)
        self.assertEqual(403, self.start().status_code)
        self.assertEqual(403, self.client.post(self.preview_url, {"review-id": self.review.pk}).status_code)

    def test_request_template_preview_and_start(self):
        self.connect()
        response = self.client.get(self.form_url, {"review-id": self.review.pk})
        default = screening_requests.as_text(screening_requests.default("exclusion"))
        self.assertContains(response, 'name="template" id="ai-template"')
        self.assertContains(response, escape(default))
        self.assertContains(response, "<code>{{study.abstract}}</code> The study&#x27;s abstract.", html=False)
        self.assertNotContains(response, "cannot be changed")

        data = {
            "review-id": self.review.pk,
            "phase": "exclusion",
            "context-objective": "Our objective & scope",  # the window sends every context field
            "statuses": ["R", "U"],
            "template": default,
        }
        body = self.client.post(self.preview_url, data).json()
        self.assertEqual({"id": self.article.pk, "title": "A study"}, body["article"])
        self.assertEqual("jev-1.13.0", body["request"]["model"])
        self.assertEqual(
            {"review": {"objective": "Our objective & scope"}, "study": {"title": "A study", "abstract": "Text"}},
            body["request"]["state"],
        )
        self.assertEqual(
            "Not about <software> engineering", body["request"]["questions"]["exclusion"]["criteria"]["E1"]
        )

        edited = screening_requests.default("exclusion")
        edited["state"] = {"study": "{{study}}", "objective": "{{review.objective}}"}
        edited["question"]["criteria"]["none"] = "Nothing applies."
        body = self.client.post(self.preview_url, dict(data, template=json.dumps(edited))).json()
        self.assertEqual(
            {"study": {"title": "A study", "abstract": "Text"}, "objective": "Our objective & scope"},
            body["request"]["state"],
        )
        response = self.client.post(self.preview_url, dict(data, template="{"))
        self.assertEqual(400, response.status_code)
        self.assertIn("not valid JSON", response.json()["error"])

        with self.subTest(msg="the run keeps it, and the window starts from it next time"):
            response = self.start(template=json.dumps(edited))
            self.assertEqual(200, response.status_code, response.content)
            self.assertEqual(edited, ScreeningRun.objects.get(pk=response.json()["run"]["id"]).parameters["template"])
            response = self.client.get(self.form_url, {"review-id": self.review.pk})
            self.assertContains(response, escape(screening_requests.as_text(edited)))
            restored = self.client.get(self.form_url, {"review-id": self.review.pk, "defaults": 1})
            self.assertContains(restored, escape(default))  # Restore defaults puts it back
            response = self.start(template='{"state": {}, "question": {}}')
            self.assertEqual(400, response.status_code)
            self.assertIn('keep "type": "choice"', response.json()["error"])

    def test_start_errors_are_json(self):
        response = self.start()
        self.assertEqual(400, response.status_code)
        self.assertIn("Settings → Integrations", response.json()["error"])
        self.connect()
        response = self.start(threshold="0.2")
        self.assertEqual(400, response.status_code)
        self.assertIn("between 0.5 and 0.99", response.json()["error"])
        response = self.start(**{"reviewer-id": ""})
        self.assertIn("Choose the reviewer", response.json()["error"])
        response = self.start(statuses=[])
        self.assertIn("Choose the statuses", response.json()["error"])
        response = self.start(statuses=["A", "D"])
        self.assertIn("no studies with these statuses", response.json()["error"])

    def test_start_step_and_done(self):
        self.connect()
        response = self.start(guidance="Be strict.")
        self.assertEqual(200, response.status_code, response.content)
        run = response.json()["run"]
        self.assertEqual(("running", 1, 0), (run["status"], run["total"], run["processed"]))
        parameters = ScreeningRun.objects.get(pk=run["id"]).parameters
        self.assertEqual(("Edited", ["R", "U"]), (parameters["context"]["objective"], parameters["statuses"]))

        with mock.patch.object(jev, "evaluate", return_value=EXCLUDE):
            response = self.client.post(self.step_url, {"review-id": self.review.pk, "run-id": run["id"]})
        body = response.json()
        self.assertEqual(
            ("finished", 1, 1), (body["run"]["status"], body["run"]["excluded"], body["run"]["processed"])
        )
        self.assertEqual(
            [
                {
                    "title": "A study",
                    "outcome": "excluded",
                    "status": "Rejected",  # a status the study list has, never "excluded" or "passed"
                    "kept": None,
                    "p_exclude": 0.96,
                    "p_include": None,
                    "criteria": "E1",
                    "error": "",
                }
            ],
            body["results"],
        )
        self.article.refresh_from_db()
        self.assertEqual(
            (Article.REJECTED, self.criteria, self.bot),
            (self.article.status, self.article.selection_criteria, self.article.updated_by),
        )
        self.assertEqual("R", StudyDecision.objects.get(article=self.article, user=self.bot).status)
        studies = self.client.get(
            reverse("reviews:conducting:source_articles"), {"review-id": self.review.pk, "source-id": "None"}
        )
        self.assertContains(
            studies, '<td class="text-right" data-score="0.04" title="By Exclude with AI">4%</td>', html=False
        )
        self.assertContains(studies, ">AI relevance</th>", html=False)

        with self.subTest(msg="the next window preselects the last reviewer"):
            response = self.client.get(self.form_url, {"review-id": self.review.pk})
            self.assertContains(response, f'<option value="{self.bot.pk}" selected>', html=False)

    def test_an_unfinished_run_is_offered_to_continue(self):
        self.connect()
        response = self.client.get(self.form_url, {"review-id": self.review.pk})
        self.assertNotContains(response, 'js-ai-continue"', html=False)  # nothing unfinished yet
        self.assertNotContains(response, "Stop")

        run = self.start().json()["run"]  # the page was closed before the first step
        response = self.client.get(self.form_url, {"review-id": self.review.pk})
        self.assertContains(response, "stopped at")
        self.assertContains(response, "0 of 1 studies")
        self.assertContains(response, "Starting a new run below discards it.")
        script = re.search(r'id="ai-screening-unfinished"[^>]*>(.*?)</script>', response.content.decode())
        self.assertEqual(
            (run["id"], "running"), (json.loads(script.group(1))["id"], json.loads(script.group(1))["status"])
        )

        with self.subTest(msg="continuing is stepping the same run"):
            with mock.patch.object(jev, "evaluate", return_value=EXCLUDE):
                body = self.client.post(self.step_url, {"review-id": self.review.pk, "run-id": run["id"]}).json()
            self.assertEqual(("finished", 1), (body["run"]["status"], body["run"]["excluded"]))

    def test_a_run_driven_elsewhere_is_not_offered(self):
        self.connect()
        ArticleFactory(review=self.review, source=self.source, title="Another", abstract="x")
        run = ScreeningRun.objects.get(pk=self.start().json()["run"]["id"])
        with mock.patch.object(jev, "evaluate", return_value=EXCLUDE):
            ai_screening.process_step(run=run, actor=self.owner, size=1)  # another window drives it
        response = self.client.get(self.form_url, {"review-id": self.review.pk})
        self.assertContains(response, "is in progress in")
        self.assertNotContains(response, "js-ai-continue btn", html=False)
        self.assertNotContains(response, 'class="btn btn-warning btn-sm js-ai-continue"', html=False)

    def test_interruptions_are_reported_and_unknown_runs_rejected(self):
        self.connect()
        run = self.start().json()["run"]
        error = jev.JevError("Jev rejected the API key. Update it in Settings → Integrations.", status=401, fatal=True)
        with mock.patch.object(jev, "evaluate", side_effect=error):
            body = self.client.post(self.step_url, {"review-id": self.review.pk, "run-id": run["id"]}).json()
        self.assertEqual(("running", [], 0), (body["run"]["status"], body["results"], body["run"]["processed"]))
        self.assertIn("rejected the API key", body["run"]["error"])
        response = self.client.post(self.step_url, {"review-id": self.review.pk, "run-id": 999999})
        self.assertEqual(400, response.status_code)
        self.assertIn("not found", response.json()["error"])
        self.assertFalse(hasattr(views_module(), "ai_screening_cancel"))


def views_module():
    from parsifal.apps.reviews.conducting import views

    return views


INCLUDE = {
    "model": "jev-1.13.0",
    "answers": {"inclusion_I1": {"type": "noul", "noul": 0.95}},
}


class IncludeWithAiViewsTest(AiScreeningViewsBase):
    """The same window and steps for phase 2, with the inclusion criteria."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.inclusion = SelectionCriteria.objects.create(
            review=cls.review, criteria_type="I", description="Implemented <tool>"
        )

    def test_inclusion_window(self):
        self.connect()
        response = self.client.get(self.form_url, {"review-id": self.review.pk, "phase": "inclusion"})
        self.assertContains(response, "Include with AI <small>inclusion criteria</small>", html=False)
        self.assertContains(response, "<code>IC1</code> Implemented &lt;tool&gt;", html=False)
        self.assertContains(response, "A study must meet <strong>all inclusion criteria</strong>", html=False)
        self.assertNotContains(response, "<code>EC1</code>", html=False)
        self.assertContains(response, '<input type="hidden" name="phase" value="inclusion">', html=False)
        # The same window as Exclude with AI: one threshold, which accepts; nothing is rejected.
        # One threshold per inclusion criterion, none for the whole run.
        self.assertRegex(response.content.decode(), r'name="threshold-I1" [^>]*value="0.9" min="0.01" max="0.99"')
        self.assertNotContains(response, 'name="threshold"')
        self.assertContains(response, "reaches that criterion's threshold")
        self.assertContains(response, "It never rejects")
        for code, checked in (("A", True), ("R", False), ("U", True), ("D", False)):
            self.assertContains(
                response,
                f'<input type="checkbox" name="statuses" value="{code}"{" checked" if checked else ""}>',
                html=False,
            )
        self.assertEqual(
            400, self.client.get(self.form_url, {"review-id": self.review.pk, "phase": "maybe"}).status_code
        )

    def test_asks_for_inclusion_criteria_first(self):
        self.connect()
        empty = ReviewFactory(author=self.owner)
        SelectionCriteria.objects.create(review=empty, criteria_type="E", description="Out")
        response = self.client.get(self.form_url, {"review-id": empty.pk, "phase": "inclusion"})
        self.assertContains(response, "The review has no inclusion criteria")

    def test_start_and_step_an_inclusion_run(self):
        self.connect()
        inclusion = {"phase": "inclusion", "threshold": None, "statuses": ["U", "A"]}  # the window has no single one
        response = self.start(**inclusion, **{"threshold-I1": "0.005"})
        self.assertEqual(400, response.status_code)
        self.assertIn("The threshold of I1 must be between 0.01 and 0.99", response.json()["error"])
        response = self.start(**inclusion, **{"threshold-I1": "0.95"})
        self.assertEqual(200, response.status_code, response.content)
        run = response.json()["run"]
        self.assertEqual(("inclusion", 1), (run["phase"], run["total"]))
        self.assertEqual({"I1": 0.95}, ScreeningRun.objects.get(pk=run["id"]).parameters["thresholds"])
        page = self.client.get(self.form_url, {"review-id": self.review.pk, "phase": "inclusion"})
        self.assertContains(page, 'name="threshold-I1" class="form-control input-sm" value="0.95"', html=False)
        with mock.patch.object(jev, "evaluate", return_value=INCLUDE):
            body = self.client.post(self.step_url, {"review-id": self.review.pk, "run-id": run["id"]}).json()
        self.assertEqual(("finished", 1), (body["run"]["status"], body["run"]["included"]))
        self.assertEqual(
            ("included", 0.95, None), tuple(body["results"][0][k] for k in ("outcome", "p_include", "p_exclude"))
        )
        self.article.refresh_from_db()
        self.assertEqual((Article.ACCEPTED, self.bot), (self.article.status, self.article.updated_by))


SCREEN_INCLUDE = {
    "model": "jev-1.13.0",
    "answers": {
        "exclusion": {"type": "choice", "probabilities": {"E1": 0.04, "none": 0.96}},
        "inclusion_I1": {"type": "noul", "noul": 0.95},
    },
}


class ScreenWithAiViewsTest(IncludeWithAiViewsTest):
    """Screen with AI: the exclusion and inclusion criteria in one window and one request per study."""

    def test_inclusion_window(self):
        pass  # the parent's, for Include with AI

    def test_asks_for_inclusion_criteria_first(self):
        self.connect()
        empty = ReviewFactory(author=self.owner)
        SelectionCriteria.objects.create(review=empty, criteria_type="E", description="Out")
        response = self.client.get(self.form_url, {"review-id": empty.pk, "phase": "screen"})
        self.assertContains(response, "The review has no inclusion criteria. Screen with AI asks about both.")

    def test_screen_window(self):
        self.connect()
        response = self.client.get(self.form_url, {"review-id": self.review.pk, "phase": "screen"})
        self.assertContains(
            response,
            "Screen with AI <small>exclusion and inclusion criteria · one request per study</small>",
            html=False,
        )
        self.assertContains(response, "<code>EC1</code> Not about &lt;software&gt; engineering", html=False)
        self.assertContains(response, "<code>IC1</code> Implemented &lt;tool&gt;", html=False)
        self.assertContains(response, 'name="threshold" id="ai-threshold"', html=False)
        self.assertContains(response, 'name="threshold-I1"', html=False)
        self.assertContains(response, "Exclusion threshold")
        self.assertContains(response, '<input type="hidden" name="phase" value="screen">', html=False)
        for code, checked in (("A", True), ("R", True), ("U", True), ("D", False)):
            self.assertContains(
                response,
                f'<input type="checkbox" name="statuses" value="{code}"{" checked" if checked else ""}>',
                html=False,
            )

    def test_start_and_step_an_inclusion_run(self):
        self.connect()
        screen = {"phase": "screen", "statuses": ["U"], "threshold-I1": "0.9", "criteria-sent": "1"}
        response = self.start(**screen, criteria=[self.criteria.pk])
        self.assertIn("Choose at least one inclusion criterion", response.json()["error"])
        response = self.start(**screen, criteria=[self.criteria.pk, self.inclusion.pk])
        self.assertEqual(200, response.status_code, response.content)
        run = response.json()["run"]
        self.assertEqual(("screen", 1), (run["phase"], run["total"]))
        with mock.patch.object(jev, "evaluate", return_value=SCREEN_INCLUDE) as evaluate:
            body = self.client.post(self.step_url, {"review-id": self.review.pk, "run-id": run["id"]}).json()
        self.assertEqual(["exclusion", "inclusion_I1"], list(evaluate.call_args.kwargs["questions"]))
        self.assertEqual(("finished", 1, 0), (body["run"]["status"], body["run"]["included"], body["run"]["excluded"]))
        self.assertEqual(
            ("included", 0.95, 0.04), tuple(body["results"][0][k] for k in ("outcome", "p_include", "p_exclude"))
        )
        self.article.refresh_from_db()
        self.assertEqual(Article.ACCEPTED, self.article.status)


class LastRunViewsTest(AiScreeningViewsBase):
    """The window opens with every setting of the action's last run; Restore defaults puts Parsifal's back."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.year = SelectionCriteria.objects.create(review=cls.review, criteria_type="E", description="Old year")

    def test_the_last_runs_settings_and_restore_defaults(self):
        self.connect()
        response = self.start(
            guidance="Be strict.",
            threshold="0.8",
            statuses=["U"],
            **{"criteria-sent": "1", "criteria": [self.criteria.pk]},
        )
        run = ScreeningRun.objects.get(pk=response.json()["run"]["id"])
        self.assertEqual([self.year.pk], run.parameters["skipped_criteria"])
        page = self.client.get(self.form_url, {"review-id": self.review.pk})
        self.assertContains(
            page, f"The settings of the last Exclude with AI run, <strong>run {run.pk}</strong>", html=False
        )
        self.assertContains(page, "Restore defaults")
        self.assertContains(page, ">Be strict.</textarea>", html=False)
        self.assertContains(page, 'value="0.8"', html=False)
        self.assertContains(page, f'name="criteria" value="{self.criteria.pk}" checked>', html=False)
        self.assertContains(page, f'name="criteria" value="{self.year.pk}">', html=False)  # left out last time
        self.assertContains(page, 'name="statuses" value="U" checked', html=False)
        self.assertNotContains(page, 'name="statuses" value="R" checked', html=False)

        restored = self.client.get(self.form_url, {"review-id": self.review.pk, "defaults": 1})
        self.assertContains(restored, "Parsifal's default settings.")
        self.assertNotContains(restored, ">Be strict.</textarea>", html=False)
        self.assertContains(restored, f'name="criteria" value="{self.year.pk}" checked>', html=False)
        self.assertContains(restored, 'name="statuses" value="R" checked', html=False)
        # Another action has its own last run: none yet.
        inclusion = self.client.get(self.form_url, {"review-id": self.review.pk, "phase": "inclusion"})
        self.assertNotContains(inclusion, "The settings of the last")
