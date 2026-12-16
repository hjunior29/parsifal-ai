from django.test import TestCase

from parsifal.apps.accounts import agents
from parsifal.apps.core.exceptions import NotFound, ValidationError
from parsifal.apps.reviews.models import DataExtractionField, SearchSession, StudyDecision
from parsifal.apps.reviews.services import analytics, extraction, quality, reports
from parsifal.apps.reviews.tests.factories import (
    ArticleFactory,
    DataExtractionFieldFactory,
    DataExtractionLookupFactory,
    QualityAnswerFactory,
    QualityQuestionFactory,
    ReviewFactory,
    SelectionCriteriaFactory,
    SourceFactory,
)


class TestAnalytics(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.scopus = SourceFactory(name="Scopus")
        cls.ieee = SourceFactory(name="IEEE")
        cls.review = ReviewFactory(sources=[cls.scopus, cls.ieee])
        ArticleFactory(review=cls.review, source=cls.scopus, status="A", year="2020")
        ArticleFactory(review=cls.review, source=cls.scopus, status="A", year="2021")
        ArticleFactory(review=cls.review, source=cls.scopus, status="R", year="2021")
        ArticleFactory(review=cls.review, source=cls.ieee, status="A", year="n.d.")

    def test_selection_by_source(self):
        rows = analytics.selection_by_source(self.review)
        self.assertEqual([("IEEE", 1, 1), ("Scopus", 3, 2)], [(r["source"], r["total"], r["accepted"]) for r in rows])

    def test_final_selection_by_year(self):
        rows = analytics.final_selection_by_year(self.review)
        self.assertEqual([(2021, 1), (2020, 1), (None, 1)], [(r["year"], r["count"]) for r in rows])


class TestSelectionAnalytics(TestCase):
    """The numbers and rankings added below the first charts of Data Analysis."""

    @classmethod
    def setUpTestData(cls):
        cls.scopus = SourceFactory(name="Scopus")
        cls.ieee = SourceFactory(name="IEEE")
        cls.review = ReviewFactory(sources=[cls.scopus, cls.ieee])
        # Listed alphabetically: "Not a primary study" (E1), "Not in English" (E2); "About tools" (I1).
        cls.primary = SelectionCriteriaFactory(review=cls.review, criteria_type="E", description="Not a primary study")
        cls.english = SelectionCriteriaFactory(review=cls.review, criteria_type="E", description="Not in English")
        cls.tools = SelectionCriteriaFactory(review=cls.review, criteria_type="I", description="About tools")
        for status, criterion, year, source in (
            ("R", cls.english, "2021", cls.scopus),
            ("R", cls.english, "2022", cls.scopus),
            ("R", cls.primary, "2022", cls.ieee),
            ("R", None, "2022", cls.ieee),
            ("A", cls.tools, "2022", cls.scopus),
            ("A", None, "n.d.", cls.scopus),
            ("U", None, "2021", cls.ieee),
            ("D", None, "2021", cls.scopus),
            ("D", None, "2021", cls.scopus),
            ("U", None, "2023", cls.scopus),
        ):
            ArticleFactory(review=cls.review, source=source, status=status, selection_criteria=criterion, year=year)

    def test_selection_summary(self):
        summary = analytics.selection_summary(self.review)
        self.assertEqual(
            (10, 2, 8, 2, 4, 2, 2),
            tuple(
                summary[k] for k in ("total", "duplicated", "unique", "accepted", "rejected", "unclassified", "final")
            ),
        )
        self.assertEqual(
            (0.2, 0.25, 0.5, 0.25),
            tuple(summary[f"{k}_share"] for k in ("duplicated", "accepted", "rejected", "unclassified")),
        )
        self.assertEqual(
            [("IEEE", 3, 0, 2, 1, 0), ("Scopus", 7, 2, 2, 1, 2)],
            [
                (r["source"], r["total"], r["accepted"], r["rejected"], r["unclassified"], r["duplicated"])
                for r in summary["by_source"]
            ],
        )
        empty = analytics.selection_summary(ReviewFactory())
        self.assertEqual((0, None, None), (empty["total"], empty["duplicated_share"], empty["accepted_share"]))

    def test_criteria_most_used_first(self):
        usage = analytics.criteria_usage(self.review)
        self.assertEqual(
            [("EC2", "Not in English", 2), ("EC1", "Not a primary study", 1)],
            [(r["key"], r["description"], r["studies"]) for r in usage["exclusion"]],
        )
        self.assertEqual([("IC1", 1)], [(r["key"], r["studies"]) for r in usage["inclusion"]])
        self.assertEqual((1, 1), (usage["rejected_without_criterion"], usage["accepted_without_criterion"]))

    def test_studies_by_year_without_duplicates(self):
        self.assertEqual(
            [
                {"year": 2021, "accepted": 0, "rejected": 1, "unclassified": 1},
                {"year": 2022, "accepted": 1, "rejected": 3, "unclassified": 0},
                {"year": 2023, "accepted": 0, "rejected": 0, "unclassified": 1},
                {"year": None, "accepted": 1, "rejected": 0, "unclassified": 0},
            ],
            analytics.studies_by_year(self.review),
        )


class TestQualityAndExtractionAnalytics(TestCase):
    """The Quality Assessment and Data Extraction sections of Data Analysis."""

    @classmethod
    def setUpTestData(cls):
        cls.source = SourceFactory()
        cls.review = ReviewFactory(sources=[cls.source], quality_assessment_cutoff_score=1.0)
        cls.q1, cls.q2 = QualityQuestionFactory.create_batch(2, review=cls.review)
        cls.yes = QualityAnswerFactory(review=cls.review, description="Yes", weight=1.0)
        cls.no = QualityAnswerFactory(review=cls.review, description="No", weight=0.0)
        cls.good, cls.weak, cls.fresh = (
            ArticleFactory(review=cls.review, source=cls.source, status="A", title=title)
            for title in ("Good", "Weak", "Fresh")
        )
        rejected = ArticleFactory(review=cls.review, source=cls.source, status="R")
        for article, answers in ((cls.good, (cls.yes, cls.yes)), (cls.weak, (cls.no,)), (rejected, (cls.yes,))):
            for question, answer in zip((cls.q1, cls.q2), answers):
                quality.assess(review=cls.review, article_id=article.pk, question_id=question.pk, answer_id=answer.pk)

    def test_quality_overview(self):
        overview = analytics.quality_overview(self.review)
        self.assertEqual(
            (3, 2, 1, 1, 1, 1.0, 1, 2, 2.0),
            (
                overview["accepted"],
                overview["questions"],
                overview["assessed"],
                overview["partly"],
                overview["not_assessed"],
                overview["cutoff"],
                overview["above_cutoff"],
                overview["at_most_cutoff"],
                overview["max_score"],
            ),
        )
        self.assertEqual([{"score": 2.0, "studies": 1}], overview["scores"])  # only the fully assessed
        self.assertEqual(["Yes", "No"], [answer["description"] for answer in overview["answers"]])
        q1, q2 = overview["by_question"]
        self.assertEqual(("QA1", [1, 1], 1), (q1["key"], [a["studies"] for a in q1["answers"]], q1["unanswered"]))
        self.assertEqual(("QA2", [1, 0], 2), (q2["key"], [a["studies"] for a in q2["answers"]], q2["unanswered"]))
        with self.subTest(msg="no cutoff"):
            quality.set_cutoff(review=self.review, cutoff=0)
            self.assertEqual(
                (None, None, None),
                tuple(
                    analytics.quality_overview(self.review)[key]
                    for key in ("cutoff", "above_cutoff", "at_most_cutoff")
                ),
            )

    def test_extraction_choices(self):
        one = DataExtractionFieldFactory(review=self.review, field_type=DataExtractionField.SELECT_ONE_FIELD)
        many = DataExtractionFieldFactory(review=self.review, field_type=DataExtractionField.SELECT_MANY_FIELD)
        flag = DataExtractionFieldFactory(review=self.review, field_type=DataExtractionField.BOOLEAN_FIELD)
        DataExtractionFieldFactory(review=self.review)  # text: left out
        survey, case = DataExtractionLookupFactory(field=one, value="Survey"), DataExtractionLookupFactory(
            field=one, value="Case study"
        )
        code, tests = DataExtractionLookupFactory(field=many, value="Code"), DataExtractionLookupFactory(
            field=many, value="Tests"
        )
        # The final selection: Good (score 2.0 > 1.0); Weak and Fresh are at most the cutoff.
        for article in (self.good, self.weak):
            extraction.set_value(
                review=self.review, article_id=article.pk, field_id=one.pk, value=survey.pk, evidence="p. 1"
            )
            extraction.set_value(
                review=self.review,
                article_id=article.pk,
                field_id=many.pk,
                values=[code.pk, tests.pk],
                evidence="p. 2",
            )
            extraction.set_value(
                review=self.review, article_id=article.pk, field_id=flag.pk, value="False", evidence="p. 3"
            )
        extraction.mark_done(review=self.review, article_id=self.good.pk)
        choices = analytics.extraction_choices(self.review)
        self.assertEqual((1, 1), (choices["studies"], choices["done"]))
        by_id = {field["id"]: field for field in choices["fields"]}
        self.assertEqual([one.pk, many.pk, flag.pk], [field["id"] for field in choices["fields"]])
        self.assertEqual(
            [("Survey", 1), ("Case study", 0)], [(o["value"], o["studies"]) for o in by_id[one.pk]["options"]]
        )
        self.assertEqual([("Code", 1), ("Tests", 1)], [(o["value"], o["studies"]) for o in by_id[many.pk]["options"]])
        self.assertEqual([("True", 0), ("False", 1)], [(o["value"], o["studies"]) for o in by_id[flag.pk]["options"]])
        self.assertEqual((1, 0), (by_id[many.pk]["answered"], by_id[many.pk]["unanswered"]))
        self.assertEqual(case.pk, by_id[one.pk]["options"][1]["id"])


class TestReports(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.source = SourceFactory(name="Scopus")
        cls.review = ReviewFactory(sources=[cls.source], title="Report SLR")
        cls.criteria = SelectionCriteriaFactory(review=cls.review, description="Relevant")
        cls.accepted = ArticleFactory(
            review=cls.review, source=cls.source, status="A", title="Accepted one", selection_criteria=cls.criteria
        )
        cls.rejected = ArticleFactory(review=cls.review, source=cls.source, status="R", title="Rejected one")
        cls.text_field = DataExtractionFieldFactory(review=cls.review, description="Notes")
        cls.many_field = DataExtractionFieldFactory(
            review=cls.review, description="Methods", field_type=DataExtractionField.SELECT_MANY_FIELD
        )
        cls.lookups = [DataExtractionLookupFactory(field=cls.many_field, value=v) for v in ("Case study", "Survey")]

    def test_articles_rows(self):
        columns, rows = reports.articles_rows(self.review)
        self.assertEqual("bibtex_key", columns[0])
        self.assertEqual(2, len(rows))
        row = next(r for r in rows if r["title"] == "Accepted one")
        self.assertEqual(("Scopus", "Relevant", "Accepted"), (row["source"], row["selection_criteria"], row["status"]))

    def test_extraction_rows_final_selection_only(self):
        extraction.set_value(review=self.review, article_id=self.accepted.pk, field_id=self.text_field.pk, value="ok")
        extraction.set_value(
            review=self.review,
            article_id=self.accepted.pk,
            field_id=self.many_field.pk,
            values=[lk.pk for lk in self.lookups],
        )
        columns, rows = reports.extraction_rows(self.review)
        self.assertEqual(["article", "EX1 Notes", "EX2 Methods"], columns)  # each field with its code
        self.assertEqual([{"article": "Accepted one", "EX1 Notes": "ok", "EX2 Methods": "Case study, Survey"}], rows)

    def test_build_docx(self):
        document = reports.build_docx(self.review, ["name", "sources", "bogus"])
        texts = [p.text for p in document.paragraphs]
        self.assertIn("Report SLR", texts)
        self.assertTrue(any(t.startswith("Scopus (https://") for t in texts))
        self.assertIn("Planning", texts)


class TestPrisma(TestCase):
    """The PRISMA 2020 flow diagram in numbers, from the statuses and the stage of the reviewers' decisions."""

    @classmethod
    def setUpTestData(cls):
        cls.scopus = SourceFactory(name="Scopus")
        cls.ieee = SourceFactory(name="IEEE")
        cls.snowballing = SourceFactory(name="Snowballing")
        cls.review = ReviewFactory(sources=[cls.scopus, cls.ieee, cls.snowballing])
        SearchSession.objects.create(review=cls.review, source=cls.snowballing, search_type=SearchSession.SNOWBALLING)
        SearchSession.objects.create(review=cls.review, source=cls.scopus, search_type=SearchSession.DATABASE)
        cls.person = cls.review.author
        cls.agent = agents.create_key(cls.person, name="Jev", agent_name="Jev").agent.user
        cls.language = SelectionCriteriaFactory(review=cls.review, criteria_type="E", description="Not in English")
        cls.missing = SelectionCriteriaFactory(review=cls.review, criteria_type="E", description="Full text missing")
        cls.method = SelectionCriteriaFactory(review=cls.review, criteria_type="E", description="No evaluation")
        cls.inclusion = SelectionCriteriaFactory(review=cls.review, criteria_type="I", description="Proposes a tool")

        def study(source, status, criteria=None):
            return ArticleFactory(review=cls.review, source=source, status=status, selection_criteria=criteria)

        def decide(article, user, stage, status, criteria=None):
            StudyDecision.objects.create(
                review=cls.review, article=article, user=user, stage=stage, status=status, selection_criteria=criteria
            )

        TA, FT = StudyDecision.TITLE_ABSTRACT, StudyDecision.FULL_TEXT
        study(cls.scopus, "D")
        study(cls.ieee, "D")
        study(cls.scopus, "U")  # awaiting the screening
        for _ in range(3):  # rejected at the screening by the AI agent alone
            decide(study(cls.scopus, "R"), cls.agent, TA, "R")
        both = study(cls.ieee, "R")  # the agent and a person
        decide(both, cls.agent, TA, "R")
        decide(both, cls.person, TA, "R")
        study(cls.ieee, "R")  # rejected in the list, no decision: a person
        decide(study(cls.scopus, "A"), cls.agent, TA, "A")  # accepted at the screening: awaiting the full text
        for _ in range(2):
            decide(study(cls.scopus, "A"), cls.person, FT, "A")  # included
        decide(study(cls.ieee, "R", cls.language), cls.person, FT, "R", cls.language)
        decide(study(cls.ieee, "R", cls.missing), cls.person, FT, "R", cls.missing)
        decide(study(cls.scopus, "R"), cls.person, FT, "R", cls.method)  # the reason of its full-text decision
        decide(study(cls.snowballing, "A"), cls.person, FT, "A")
        decide(study(cls.snowballing, "R", cls.method), cls.person, FT, "R", cls.method)
        study(cls.snowballing, "R", cls.language)  # no full-text decision: excluded at the screening
        study(cls.snowballing, "D")

    def test_the_boxes(self):
        prisma = analytics.prisma(self.review)
        self.assertEqual([{"source": "IEEE", "records": 5}, {"source": "Scopus", "records": 9}], prisma["databases"])
        self.assertEqual((14, 2, 12), (prisma["records"], prisma["duplicates"], prisma["screened"]))
        self.assertEqual(
            (5, 2, 3), (prisma["excluded"], prisma["excluded_by_people"], prisma["excluded_by_automation"])
        )
        self.assertEqual((6, 0, 5), (prisma["sought"], prisma["not_retrieved"], prisma["assessed"]))
        self.assertEqual(
            [  # each with its code (services.codes), in the order of the criteria
                {"reason": "EC1 Not in English", "studies": 1},
                {"reason": "EC2 Full text missing", "studies": 1},
                {"reason": "EC3 No evaluation", "studies": 1},
            ],
            prisma["excluded_reports"],
        )
        self.assertEqual((1, 1), (prisma["awaiting_screening"], prisma["awaiting_full_text"]))
        self.assertEqual(
            {
                "methods": [{"method": "Citation searching", "records": 4}],
                "records": 4,
                "already_in_review": 0,  # no snowballing collection
                "duplicates": 1,
                "screened": 3,
                "excluded": 1,  # rejected before the full text: never sought, assessed or excluded with a reason
                "excluded_by_people": 1,
                "excluded_by_automation": 0,
                "excluded_by_round": None,
                "sought": 2,
                "not_retrieved": 0,
                "assessed": 2,
                "excluded_reports": [{"reason": "EC3 No evaluation", "studies": 1}],
                "included": 1,
            },
            prisma["other_methods"],
        )
        self.assertEqual(3, prisma["included"])  # 2 from the databases, 1 from snowballing
        self.assertEqual(prisma["screened"], prisma["excluded"] + prisma["sought"] + prisma["awaiting_screening"])

    def test_a_rapid_review_screens_the_other_methods_by_round(self):
        review = ReviewFactory(sources=[self.snowballing], review_type="rapid")
        SearchSession.objects.create(review=review, source=self.snowballing, search_type=SearchSession.SNOWBALLING)
        agent = agents.create_key(review.author, name="Jev", agent_name="Jev").agent.user

        def candidate(status, *decided):
            article = ArticleFactory(review=review, source=self.snowballing, status=status)
            for user, stage, decision in decided:
                StudyDecision.objects.create(review=review, article=article, user=user, stage=stage, status=decision)

        candidate("R", (review.author, StudyDecision.TITLE, "R"))  # rejected by its title in the reference list
        candidate("R", (agent, StudyDecision.TITLE_ABSTRACT, "R"))
        candidate("A", (review.author, StudyDecision.TITLE, "A"), (review.author, StudyDecision.FULL_TEXT, "A"))
        other = analytics.prisma(review)["other_methods"]
        self.assertEqual(
            (3, 3, 2, 1, 1, 1, 1, 1),
            tuple(
                other[key]
                for key in (
                    "records",
                    "screened",
                    "excluded",
                    "excluded_by_people",
                    "excluded_by_automation",
                    "sought",
                    "assessed",
                    "included",
                )
            ),
        )
        self.assertEqual([], other["excluded_reports"])
        self.assertEqual(
            [("title", 1), ("title_abstract", 1)],
            [(row["stage"], row["excluded"]) for row in other["excluded_by_round"]],
        )

    def test_not_retrieved_is_a_criterion_of_the_full_text(self):
        analytics.set_prisma_not_retrieved(review=self.review, criteria_id=self.missing.pk)
        prisma = analytics.prisma(self.review)
        self.assertEqual((6, 1, 4), (prisma["sought"], prisma["not_retrieved"], prisma["assessed"]))
        self.assertNotIn("EC2 Full text missing", [row["reason"] for row in prisma["excluded_reports"]])
        self.assertEqual(self.missing.pk, prisma["not_retrieved_criteria_id"])
        analytics.set_prisma_not_retrieved(review=self.review, criteria_id=0)
        self.assertIsNone(analytics.prisma(self.review)["not_retrieved_criteria_id"])

    def test_the_criterion_must_be_one_of_the_reviews_exclusion_criteria(self):
        with self.assertRaisesMessage(ValidationError, "Choose an exclusion criterion."):
            analytics.set_prisma_not_retrieved(review=self.review, criteria_id=self.inclusion.pk)
        with self.assertRaises(NotFound):
            analytics.set_prisma_not_retrieved(review=self.review, criteria_id=SelectionCriteriaFactory().pk)

    def test_an_empty_review(self):
        prisma = analytics.prisma(ReviewFactory())
        self.assertEqual(
            (0, 0, 0, 0, None),
            (prisma["records"], prisma["screened"], prisma["sought"], prisma["included"], prisma["other_methods"]),
        )
