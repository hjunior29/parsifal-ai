import datetime

from django.test import TestCase

from parsifal.apps.core.exceptions import NotFound, ValidationError
from parsifal.apps.reviews.models import DataExtraction, DataExtractionField
from parsifal.apps.reviews.services import extraction
from parsifal.apps.reviews.tests.factories import (
    ArticleFactory,
    DataExtractionFieldFactory,
    DataExtractionLookupFactory,
    ReviewFactory,
    SourceFactory,
)


class TestFields(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.review = ReviewFactory()

    def test_add_select_field_with_lookups(self):
        field = extraction.add_field(
            review=self.review,
            description="Method",
            field_type="O",
            lookup_values=["Case study", " Survey ", "", "Survey"],
        )
        self.assertEqual(
            ["Case study", "Survey"], list(field.dataextractionlookup_set.values_list("value", flat=True))
        )

    def test_update_lookups_syncs(self):
        field = extraction.add_field(review=self.review, description="M", field_type="M", lookup_values=["a", "b"])
        keep = field.dataextractionlookup_set.get(value="a")
        extraction.update_field(review=self.review, field_id=field.pk, lookup_values=["a", "c"])
        self.assertEqual(["a", "c"], list(field.dataextractionlookup_set.values_list("value", flat=True)))
        with self.subTest(msg="existing lookup row preserved"):
            self.assertTrue(field.dataextractionlookup_set.filter(pk=keep.pk).exists())

    def test_type_change_clears_values_and_lookups(self):
        source = SourceFactory()
        self.review.sources.add(source)
        article = ArticleFactory(review=self.review, source=source)
        field = extraction.add_field(review=self.review, description="M", field_type="M", lookup_values=["a"])
        lookup = field.dataextractionlookup_set.get()
        extraction.set_value(review=self.review, article_id=article.pk, field_id=field.pk, values=[lookup.pk])
        extraction.update_field(review=self.review, field_id=field.pk, field_type="S")
        row = DataExtraction.objects.get(article=article, field=field)
        self.assertEqual(("", 0, 0), (row.value, row.select_values.count(), field.dataextractionlookup_set.count()))

    def test_invalid_type_reorder_and_scoping(self):
        with self.assertRaises(ValidationError):
            extraction.add_field(review=self.review, description="x", field_type="Z")
        fields = DataExtractionFieldFactory.create_batch(2, review=self.review)
        extraction.reorder_fields(review=self.review, ordered_ids=[fields[1].pk, fields[0].pk])
        self.assertEqual(fields[1].pk, self.review.dataextractionfield_set.order_by("order").first().pk)
        with self.assertRaises(NotFound):
            extraction.remove_field(review=self.review, field_id=DataExtractionFieldFactory().pk)


class TestValues(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.source = SourceFactory()
        cls.review = ReviewFactory(sources=[cls.source])
        cls.actor = cls.review.author
        cls.article = ArticleFactory(review=cls.review, source=cls.source, status="A")

    def field(self, field_type, lookups=()):
        field = DataExtractionFieldFactory(review=self.review, field_type=field_type)
        for value in lookups:
            DataExtractionLookupFactory(field=field, value=value)
        return field

    def set(self, field, **kwargs):
        return extraction.set_value(
            review=self.review, article_id=self.article.pk, field_id=field.pk, actor=self.actor, **kwargs
        )

    def test_coercions(self):
        cases = (
            (DataExtractionField.BOOLEAN_FIELD, "True", True),
            (DataExtractionField.STRING_FIELD, "  text  ", "text"),
            (DataExtractionField.FLOAT_FIELD, "3,5", 3.5),
            (DataExtractionField.INTEGER_FIELD, "42.0", 42),
            (DataExtractionField.DATE_FIELD, "12/31/2020", "2020-12-31"),
        )
        for field_type, raw, expected in cases:
            with self.subTest(field_type=field_type):
                field = self.field(field_type)
                row = self.set(field, value=raw)
                self.assertEqual(expected, extraction.serialize_value(field, row))
                self.assertEqual(self.actor, row.user)

    def test_invalid_coercion_raises_validation_error(self):
        for field_type, raw in (
            (DataExtractionField.BOOLEAN_FIELD, "maybe"),
            (DataExtractionField.FLOAT_FIELD, "abc"),
            (DataExtractionField.INTEGER_FIELD, "1.5x"),
            (DataExtractionField.DATE_FIELD, "2020-12-31"),
        ):
            with self.subTest(field_type=field_type):
                with self.assertRaises(ValidationError):
                    self.set(self.field(field_type), value=raw)

    def test_select_one_and_many_have_set_semantics(self):
        one = self.field(DataExtractionField.SELECT_ONE_FIELD, ["x", "y"])
        x, y = one.dataextractionlookup_set.order_by("value")
        self.set(one, value=x.pk)
        self.set(one, value=y.pk)
        self.assertEqual(
            "y", extraction.serialize_value(one, DataExtraction.objects.get(article=self.article, field=one))
        )
        self.set(one, value=None)
        self.assertIsNone(extraction.serialize_value(one, DataExtraction.objects.get(article=self.article, field=one)))

        many = self.field(DataExtractionField.SELECT_MANY_FIELD, ["a", "b", "c"])
        a, b, c = many.dataextractionlookup_set.order_by("value")
        self.set(many, values=[a.pk, b.pk])
        self.set(many, values=[b.pk, c.pk])
        row = DataExtraction.objects.get(article=self.article, field=many)
        self.assertEqual(["b", "c"], sorted(extraction.serialize_value(many, row)))

    def test_toggle_legacy_semantics(self):
        many = self.field(DataExtractionField.SELECT_MANY_FIELD, ["a"])
        lookup = many.dataextractionlookup_set.get()
        extraction.toggle_select_value(
            review=self.review, article_id=self.article.pk, field_id=many.pk, lookup_id=lookup.pk
        )
        self.assertEqual(1, DataExtraction.objects.get(article=self.article, field=many).select_values.count())
        extraction.toggle_select_value(
            review=self.review, article_id=self.article.pk, field_id=many.pk, lookup_id=lookup.pk
        )
        self.assertEqual(0, DataExtraction.objects.get(article=self.article, field=many).select_values.count())
        with self.assertRaises(ValidationError):
            extraction.toggle_select_value(
                review=self.review, article_id=self.article.pk, field_id=self.field("S").pk, lookup_id=lookup.pk
            )

    def test_lookup_scoping(self):
        many = self.field(DataExtractionField.SELECT_MANY_FIELD, ["a"])
        foreign_lookup = DataExtractionLookupFactory()
        with self.assertRaises(NotFound):
            self.set(many, values=[foreign_lookup.pk])

    def test_mark_done_and_article_values(self):
        extraction.mark_done(review=self.review, article_id=self.article.pk, done=True)
        self.article.refresh_from_db()
        self.assertTrue(self.article.finished_data_extraction)
        field = self.field(DataExtractionField.DATE_FIELD)
        self.set(field, value="01/02/2021")
        rows = extraction.article_values(review=self.review, article_id=self.article.pk)
        self.assertEqual([(field.pk, "2021-01-02")], [(r["field"].pk, r["value"]) for r in rows])
        self.assertEqual(datetime.date(2021, 1, 2), rows[0]["extraction"].get_value())


class ExtractionTestCase(TestCase):
    """A study of the final selection and a form of three fields: a text, a number and a select-many."""

    @classmethod
    def setUpTestData(cls):
        cls.source = SourceFactory()
        cls.review = ReviewFactory(sources=[cls.source])
        cls.article = ArticleFactory(review=cls.review, source=cls.source, status="A", title="A study")
        cls.country = DataExtractionFieldFactory(review=cls.review, description="Country", order=0)
        cls.year = DataExtractionFieldFactory(
            review=cls.review, description="Year", field_type=DataExtractionField.INTEGER_FIELD, order=1
        )
        cls.methods = DataExtractionFieldFactory(
            review=cls.review, description="Methods", field_type=DataExtractionField.SELECT_MANY_FIELD, order=2
        )
        cls.survey = DataExtractionLookupFactory(field=cls.methods, value="Survey")

    def set(self, field, **kwargs):
        return extraction.set_value(review=self.review, article_id=self.article.pk, field_id=field.pk, **kwargs)

    def done(self):
        return extraction.mark_done(review=self.review, article_id=self.article.pk)


class TestEvidence(ExtractionTestCase):
    """Each value extracted comes with its evidence: the study is done only when every value has one."""

    def test_a_value_with_its_evidence(self):
        row = self.set(self.country, value="Brazil", evidence="  p. 3, Table 2: participants from Brazil  ")
        self.assertEqual(("Brazil", "p. 3, Table 2: participants from Brazil"), (row.value, row.evidence))
        row = self.set(self.country, value="Chile")  # no evidence given: it stays
        self.assertEqual("p. 3, Table 2: participants from Brazil", row.evidence)
        row = extraction.set_evidence(
            review=self.review, article_id=self.article.pk, field_id=self.country.pk, evidence="p. 4"
        )
        self.assertEqual(("Chile", "p. 4"), (row.value, row.evidence))
        with self.assertRaises(ValidationError):
            self.set(self.country, value="Chile", evidence="x" * 4001)

    def test_done_only_when_each_value_has_its_evidence(self):
        self.set(self.country, value="Brazil")
        self.set(self.year, value="")  # no value: it needs no evidence
        self.set(self.methods, values=[self.survey.pk])
        with self.assertRaises(ValidationError) as raised:
            self.done()
        self.assertIn("“Country”, “Methods”", str(raised.exception))
        self.article.refresh_from_db()
        self.assertFalse(self.article.finished_data_extraction)
        self.assertEqual(
            ["Country", "Methods"], [field.description for field in extraction.missing_evidence(self.article)]
        )
        self.set(self.country, value="Brazil", evidence="Abstract")
        extraction.set_evidence(
            review=self.review, article_id=self.article.pk, field_id=self.methods.pk, evidence="Section 3"
        )
        self.assertTrue(self.done().finished_data_extraction)
        # Marking it as not done needs nothing.
        self.assertFalse(
            extraction.mark_done(review=self.review, article_id=self.article.pk, done=False).finished_data_extraction
        )

    def test_counts_and_values(self):
        self.set(self.country, value="Brazil")
        self.set(self.year, value="2020", evidence="Front page")
        studies = {study.pk: study for study in extraction.extraction_list(self.review)}
        self.assertEqual(
            (2, 1),
            (extraction.filled(studies[self.article.pk]), extraction.without_evidence(studies[self.article.pk])),
        )
        rows = {
            row["field"].description: row
            for row in extraction.article_values(review=self.review, article_id=self.article.pk)
        }
        self.assertEqual(("", True), (rows["Country"]["evidence"], rows["Country"]["needs_evidence"]))
        self.assertEqual(("Front page", False), (rows["Year"]["evidence"], rows["Year"]["needs_evidence"]))
        self.assertEqual(("", False), (rows["Methods"]["evidence"], rows["Methods"]["needs_evidence"]))

    def test_history(self):
        self.set(self.country, value="Brazil", evidence="Abstract")
        extraction.set_evidence(
            review=self.review, article_id=self.article.pk, field_id=self.country.pk, evidence="Section 2"
        )
        extraction.set_evidence(
            review=self.review, article_id=self.article.pk, field_id=self.country.pk, evidence="Section 2"
        )  # the same: nothing
        events = list(self.review.events.order_by("pk"))
        self.assertEqual(
            [
                "Extracted “Country” for the study “A study”",
                "Changed the evidence of “Country” for the study “A study”",
            ],
            [event.summary for event in events],
        )
        self.assertEqual(
            [
                {"key": "value", "field": "Country", "before": "", "after": "Brazil"},
                {"key": "evidence", "field": "Evidence", "before": "", "after": "Abstract"},
            ],
            events[0].changes,
        )
        self.assertEqual(
            [{"key": "evidence", "field": "Evidence", "before": "Abstract", "after": "Section 2"}], events[1].changes
        )


class TestClearValues(ExtractionTestCase):
    """The extracted data deleted, keeping the form and its fields."""

    def setUp(self):
        self.other = ArticleFactory(review=self.review, source=self.source, status="A", title="Another study")
        self.set(self.country, value="Brazil", evidence="p. 3")
        self.set(self.methods, values=[self.survey.pk], evidence="Section 2")
        self.done()
        extraction.set_value(
            review=self.review, article_id=self.other.pk, field_id=self.country.pk, value="Chile", evidence="p. 1"
        )

    def clear(self, **kwargs):
        return extraction.clear_values(review=self.review, **kwargs)

    def test_values_and_evidence_of_one_field(self):
        result = self.clear(all_studies=True, field_ids=[self.country.pk])
        self.assertEqual(
            {"values": 2, "evidence": 2, "studies": 2, "undone": 1},
            {name: result[name] for name in ("values", "evidence", "studies", "undone")},
        )
        self.assertEqual(
            "Deleted 2 extracted values and 2 evidence texts of 2 studies; 1 study went back to not done.",
            result["message"],
        )
        self.assertEqual([self.methods.pk], list(DataExtraction.objects.values_list("field_id", flat=True)))
        self.article.refresh_from_db()
        self.assertFalse(self.article.finished_data_extraction)
        self.assertEqual(3, self.review.dataextractionfield_set.count())  # the form stays
        event = self.review.events.order_by("pk").last()
        self.assertEqual((result["message"], ["Country"]), (event.summary, event.items))
        self.assertEqual({self.article.pk, self.other.pk}, set(event.articles.values_list("pk", flat=True)))

    def test_everything_of_one_study(self):
        result = self.clear(article_ids=[self.article.pk])
        self.assertEqual((2, 2, 1, 1), (result["values"], result["evidence"], result["studies"], result["undone"]))
        self.assertEqual([self.other.pk], list(DataExtraction.objects.values_list("article_id", flat=True)))

    def test_only_the_evidence(self):
        result = self.clear(all_studies=True, evidence_only=True)
        self.assertEqual((0, 3, 2, 1), (result["values"], result["evidence"], result["studies"], result["undone"]))
        self.assertEqual(
            "Deleted 3 evidence texts of 2 studies (the values stay); 1 study went back to not done.",
            result["message"],
        )
        self.assertEqual(3, DataExtraction.objects.count())
        self.assertFalse(DataExtraction.objects.exclude(evidence="").exists())
        self.assertEqual(
            ["Country", "Methods"], [field.description for field in extraction.missing_evidence(self.article)]
        )

    def test_nothing_to_delete_and_wrong_ids(self):
        with self.assertRaisesMessage(ValidationError, "Say whose data is deleted"):
            self.clear()  # every study only when said
        with self.assertRaisesMessage(ValidationError, "Say whose data is deleted"):
            self.clear(article_ids=[self.article.pk], all_studies=True)
        with self.assertRaisesMessage(ValidationError, "article_ids is empty"):
            self.clear(article_ids=[])
        self.assertEqual(3, DataExtraction.objects.count())
        self.clear(all_studies=True)
        events = self.review.events.count()
        result = self.clear(all_studies=True)
        self.assertEqual(("There was no extracted data to delete.", 0), (result["message"], result["studies"]))
        self.assertEqual(events, self.review.events.count())
        with self.assertRaisesMessage(ValidationError, "field_ids is empty"):
            self.clear(all_studies=True, field_ids=[])
        with self.assertRaises(NotFound):
            self.clear(article_ids=[ArticleFactory().pk])
        with self.assertRaises(NotFound):
            self.clear(all_studies=True, field_ids=[DataExtractionFieldFactory().pk])


class TestExtractionList(TestCase):
    """The studies of Data Extraction's list: the final selection, searched, done or not."""

    @classmethod
    def setUpTestData(cls):
        cls.source = SourceFactory()
        cls.review = ReviewFactory(sources=[cls.source])
        cls.text = DataExtractionFieldFactory(review=cls.review)
        cls.many = DataExtractionFieldFactory(review=cls.review, field_type=DataExtractionField.SELECT_MANY_FIELD)
        cls.lookup = DataExtractionLookupFactory(field=cls.many)
        cls.beta = ArticleFactory(review=cls.review, source=cls.source, status="A", title="Beta")
        cls.alpha = ArticleFactory(
            review=cls.review, source=cls.source, status="A", title="Alpha", finished_data_extraction=True
        )
        ArticleFactory(review=cls.review, source=cls.source, status="U", title="Unclassified")

    def test_final_selection_by_title_searched_and_done(self):
        def titles(**kwargs):
            return [article.title for article in extraction.extraction_list(self.review, **kwargs)]

        self.assertEqual(["Alpha", "Beta"], titles())
        self.assertEqual(["Beta"], titles(query="bet"))
        self.assertEqual(["Alpha"], titles(done=True))
        self.assertEqual(["Beta"], titles(done=False))

    def test_filled_counts_the_fields_with_a_value(self):
        def filled():
            return {a.title: extraction.filled(a) for a in extraction.extraction_list(self.review)}

        self.assertEqual({"Alpha": 0, "Beta": 0}, filled())
        extraction.set_value(review=self.review, article_id=self.beta.pk, field_id=self.text.pk, value="notes")
        extraction.set_value(review=self.review, article_id=self.beta.pk, field_id=self.many.pk, values=[])
        self.assertEqual({"Alpha": 0, "Beta": 1}, filled())  # an empty selection is no value
        extraction.set_value(
            review=self.review, article_id=self.beta.pk, field_id=self.many.pk, values=[self.lookup.pk]
        )
        self.assertEqual({"Alpha": 0, "Beta": 2}, filled())
