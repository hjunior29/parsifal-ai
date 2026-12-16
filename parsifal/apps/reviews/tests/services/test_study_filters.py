from django.http import QueryDict
from django.test import TestCase

from parsifal.apps.authentication.tests.factories import UserFactory
from parsifal.apps.core.exceptions import ValidationError
from parsifal.apps.core.models import StoredFile
from parsifal.apps.reviews.models import Article, SelectionCriteria, StudyDecision
from parsifal.apps.reviews.services import studies, study_filters
from parsifal.apps.reviews.tests.factories import (
    ArticleFactory,
    ReviewFactory,
    SelectionCriteriaFactory,
    SourceFactory,
)


class TestStudyFilters(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.source = SourceFactory()
        cls.review = ReviewFactory(sources=[cls.source])
        cls.other = UserFactory()
        cls.review.co_authors.add(cls.other)
        cls.ic = SelectionCriteriaFactory(review=cls.review, criteria_type=SelectionCriteria.INCLUSION)
        cls.ec1 = SelectionCriteriaFactory(review=cls.review, criteria_type=SelectionCriteria.EXCLUSION)
        cls.ec2 = SelectionCriteriaFactory(review=cls.review, criteria_type=SelectionCriteria.EXCLUSION)

        def study(title, **fields):
            return ArticleFactory(review=cls.review, source=cls.source, title=title, **fields)

        cls.no_pdf = study("Unclassified without PDF", year="2019", document_type="Article", language="English")
        pdf = StoredFile.objects.create(key="k1", filename="a.pdf", content_type="application/pdf", size=1, sha256="x")
        cls.with_pdf = study("Unclassified with PDF", pdf=pdf, year="2021", abstract="An abstract", doi="10.1/a")
        cls.rejected1 = study(
            "Rejected by EC1", status=Article.REJECTED, selection_criteria=cls.ec1, comments="Off topic", year="2023"
        )
        cls.rejected2 = study("Rejected by EC2", status=Article.REJECTED, selection_criteria=cls.ec2, journal="IST")
        cls.accepted = study("Accepted by IC", status=Article.ACCEPTED, selection_criteria=cls.ic, language="German")
        author = cls.review.author
        for article, user, status in (
            (cls.accepted, author, Article.ACCEPTED),
            (cls.accepted, cls.other, Article.REJECTED),  # a conflict
            (cls.rejected1, author, Article.REJECTED),
            (cls.rejected1, cls.other, Article.REJECTED),
        ):
            StudyDecision.objects.create(review=cls.review, article=article, user=user, status=status)

    def titles(self, **params):
        filters = study_filters.parse(params)
        return sorted(article.title for article in studies.list_articles(self.review, filters=filters))

    def test_no_filter_lists_every_study(self):
        self.assertEqual(5, len(self.titles()))
        self.assertFalse(study_filters.parse({}))
        self.assertFalse(study_filters.parse({"status": "ALL"}))

    def test_filters_combine_and_values_widen(self):
        self.assertEqual(["Unclassified without PDF"], self.titles(status="U", full_text="no"))
        self.assertEqual(["Unclassified with PDF"], self.titles(status="U", full_text="yes"))
        self.assertEqual(["Accepted by IC", "Rejected by EC1", "Rejected by EC2"], self.titles(status="A,R"))
        self.assertEqual(["Rejected by EC1"], self.titles(status="R", comments="yes"))

    def test_criteria(self):
        self.assertEqual(["Rejected by EC1"], self.titles(criteria=str(self.ec1.pk)))
        self.assertEqual(["Rejected by EC1", "Rejected by EC2"], self.titles(criteria="E"))
        self.assertEqual(["Accepted by IC", "Rejected by EC2"], self.titles(criteria=f"I,{self.ec2.pk}"))
        self.assertEqual(["Unclassified with PDF", "Unclassified without PDF"], self.titles(criteria="none"))

    def test_metadata(self):
        self.assertEqual(["Rejected by EC1", "Unclassified with PDF"], self.titles(year_from="2021"))
        self.assertEqual(["Unclassified with PDF"], self.titles(year_from="2021", year_to="2022"))
        self.assertEqual(["Unclassified with PDF"], self.titles(abstract="yes"))
        self.assertEqual(["Unclassified with PDF"], self.titles(doi="yes"))
        self.assertEqual(["Unclassified without PDF"], self.titles(document_type="article"))
        self.assertEqual(["Accepted by IC", "Unclassified without PDF"], self.titles(language="English|german"))
        self.assertEqual(3, len(self.titles(language="none")))
        self.assertEqual(["Rejected by EC2"], self.titles(journal="ist"))
        self.assertEqual(5, len(self.titles(origin="search")))
        self.assertEqual([], self.titles(origin="snowballing"))
        self.assertEqual(5, len(self.titles(ai="unscreened")))
        self.assertEqual([], self.titles(ai_min="10"))

    def test_reviewers(self):
        author, other = self.review.author.pk, self.other.pk
        self.assertEqual(["Accepted by IC", "Rejected by EC1"], self.titles(decided_by=str(other)))
        self.assertEqual(3, len(self.titles(pending_for=str(author))))
        self.assertEqual(["Accepted by IC"], self.titles(included_by=str(author)))
        self.assertEqual(["Accepted by IC", "Rejected by EC1"], self.titles(excluded_by=str(other)))
        self.assertEqual(["Accepted by IC"], self.titles(conflict="yes"))

    def test_search_reaches_authors_keywords_and_abstract(self):
        ArticleFactory(review=self.review, source=self.source, title="T1", author="Kitchenham, B.")
        ArticleFactory(review=self.review, source=self.source, title="T2", keywords="tertiary study")
        articles = studies.list_articles(self.review, query="kitchenham")
        self.assertEqual(["T1"], [article.title for article in articles])
        self.assertEqual(["T2"], [article.title for article in studies.list_articles(self.review, query="tertiary")])
        self.assertEqual(
            ["Unclassified with PDF"], [a.title for a in studies.list_articles(self.review, query="an abstract")]
        )

    def test_bulk_selection_uses_the_filters(self):
        ids = studies.selected_ids(
            self.review, all_matching=True, filters=study_filters.parse({"status": "U", "full_text": "no"})
        )
        self.assertEqual([self.no_pdf.pk], ids)

    def test_parse_from_a_query_dict_and_back(self):
        filters = study_filters.parse(QueryDict("status=U&status=R&full_text=no&document_type=A|B&decided_by=3,4"))
        self.assertEqual(["U", "R"], filters.status)
        self.assertEqual(["A", "B"], filters.document_type)
        self.assertEqual([3, 4], filters.decided_by)
        self.assertEqual(
            {"status": "U,R", "full_text": "no", "document_type": "A|B", "decided_by": "3,4"}, filters.params()
        )

    def test_wrong_values_are_validation_errors(self):
        for params in (
            {"status": "Z"},
            {"criteria": "X"},
            {"full_text": "maybe"},
            {"year_from": "abc"},
            {"ai_min": "200"},
            {"decided_by": "alice"},
        ):
            with self.subTest(params=params), self.assertRaises(ValidationError):
                study_filters.parse(params)

    def test_chips_show_the_options_and_the_active_filters(self):
        filters = study_filters.parse({"status": "U", "criteria": "E", "year_from": "2020"})
        chips = {chip["key"]: chip for chip in study_filters.chips(filters, study_filters.options(self.review))}
        self.assertTrue(chips["status"]["active"])
        self.assertEqual(["U"], [c["value"] for c in chips["status"]["choices"] if c["checked"]])
        self.assertTrue(chips["year"]["active"])
        self.assertEqual(2020, chips["year"]["low"])
        self.assertFalse(chips["full_text"]["active"])
        criteria = [choice["label"] for choice in chips["criteria"]["choices"]]
        self.assertEqual(6, len(criteria))  # 3 criteria + any inclusion, any exclusion, none
        reviewers = [choice["value"] for choice in chips["decided_by"]["choices"]]
        self.assertIn(str(self.other.pk), reviewers)
        self.assertEqual(["Article", "(none)"], [c["label"] for c in chips["document_type"]["choices"]])
