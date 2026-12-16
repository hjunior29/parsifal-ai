import hashlib
import io
import json
import tarfile

from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.test import TestCase, override_settings

from parsifal.apps.accounts import agents
from parsifal.apps.accounts.models import Agent
from parsifal.apps.authentication.tests.factories import UserFactory
from parsifal.apps.core.exceptions import PermissionDenied, ValidationError
from parsifal.apps.core.models import StoredFile
from parsifal.apps.core.tests.files import PDF, TemporaryFilesMixin
from parsifal.apps.reviews.models import (
    Article,
    DataExtraction,
    Keyword,
    ManuscriptVersion,
    ProcessChecklistItem,
    QualityAssessment,
    Question,
    Review,
    ReviewBackup,
    ReviewEvent,
    ReviewTestSetArticle,
    ScreeningResult,
    ScreeningRun,
    SearchSession,
    StudyDecision,
    ValidityThreat,
)
from parsifal.apps.reviews.services import extraction, full_texts, history, manuscripts, quality, review_backups
from parsifal.apps.reviews.tests.factories import (
    DataExtractionFieldFactory,
    DefaultSourceFactory,
    QualityAnswerFactory,
    QualityQuestionFactory,
    ReviewFactory,
    SelectionCriteriaFactory,
    SourceFactory,
)


class ReviewBackupsTestCase(TemporaryFilesMixin, TestCase):
    """A review with something of everything it can hold."""

    @classmethod
    def setUpTestData(cls):
        cls.owner = UserFactory(username="owner")
        cls.colleague = UserFactory(username="colleague")
        cls.scopus = DefaultSourceFactory(name="Scopus")
        cls.custom = SourceFactory(name="Our own list")
        cls.review = ReviewFactory(
            author=cls.owner, co_authors=[cls.colleague], sources=[cls.scopus, cls.custom], objective="Why"
        )
        review = cls.review
        cls.agent = agents.create_key(cls.owner, name="Jev", agent_name="Jev")
        parent = Question.objects.create(review=review, question="RQ1")
        Question.objects.create(review=review, question="RQ1.1", parent_question=parent)
        cls.exclusion = SelectionCriteriaFactory(review=review, criteria_type="E", description="Not in English")
        cls.inclusion = SelectionCriteriaFactory(review=review, criteria_type="I", description="Proposes a tool")
        cls.missing = SelectionCriteriaFactory(review=review, criteria_type="E", description="Full text missing")
        review.prisma_not_retrieved = cls.missing
        review.save()
        session = SearchSession.objects.create(review=review, source=cls.scopus, search_string="agents AND tests")
        keyword = Keyword.objects.create(review=review, description="agent", related_to="I")
        Keyword.objects.create(review=review, description="bot", related_to="I", synonym_of=keyword)
        question = QualityQuestionFactory(review=review, description="Is it clear?")
        yes = QualityAnswerFactory(review=review, description="Yes", weight=1.0)
        country = DataExtractionFieldFactory(review=review, description="Country", field_type="M")
        brazil = country.dataextractionlookup_set.create(value="Brazil")
        country.dataextractionlookup_set.create(value="Portugal")
        ProcessChecklistItem.objects.create(review=review, key="pilot", applied=True, notes="")
        ValidityThreat.objects.create(
            review=review, title="One reviewer", category="Theoretical validity", mitigation="A test set"
        )
        cls.study = Article.objects.create(
            review=review, source=cls.scopus, title="A study", year="2020", status="A", found_via=session
        )
        cls.rejected = Article.objects.create(
            review=review, source=cls.custom, title="Out", status="R", selection_criteria=cls.exclusion
        )
        ReviewTestSetArticle.objects.create(
            review=review, title="A study", doi="", notes="", matched_article=cls.study
        )
        quality.assess(
            review=review, article_id=cls.study.pk, question_id=question.pk, answer_id=yes.pk, actor=cls.owner
        )
        extraction.toggle_select_value(
            review=review, article_id=cls.study.pk, field_id=country.pk, lookup_id=brazil.pk, actor=cls.colleague
        )
        agent_user = cls.agent.agent.user
        cls.ai_run = ScreeningRun.objects.create(
            review=review,
            reviewer=agent_user,
            started_by=cls.owner,
            model="jev-1",
            parameters={
                "criteria": [{"key": "E1", "id": cls.exclusion.pk, "description": "Not in English"}],
                "skipped_criteria": [cls.missing.pk],
                "source_id": cls.scopus.pk,
                "threshold": 0.9,
            },
            status="finished",
            total=1,
            error="",
        )
        StudyDecision.objects.create(
            review=review,
            article=cls.rejected,
            user=agent_user,
            status="R",
            selection_criteria=cls.exclusion,
            comments="",
            run=cls.ai_run,
        )
        ScreeningResult.objects.create(
            run=cls.ai_run,
            article=cls.rejected,
            previous_status="U",
            model="jev-1",
            error="",
            status_set="R",
            selection_criteria=cls.exclusion,
            previous_updated_by=cls.colleague,
            previous_decision={
                "status": "U",
                "criteria_id": cls.exclusion.pk,
                "comments": "",
                "run_id": cls.ai_run.pk,
            },
        )
        StudyDecision.objects.create(
            review=review, article=cls.study, user=cls.colleague, stage="full_text", status="A", comments="ok"
        )
        cls.decided_at = StudyDecision.objects.get(user=cls.colleague).decided_at

    def setUp(self):
        super().setUp()  # the files folder is emptied before each test: the PDF is attached here
        full_texts.attach_pdf(review=self.review, article_id=self.study.pk, file=ContentFile(PDF), actor=self.owner)
        paper = manuscripts.add_manuscript(review=self.review, name="Full paper", actor=self.owner)
        manuscripts.add_version(
            review=self.review,
            manuscript_id=paper.pk,
            file=ContentFile(b"\\section{Intro}", name="main.tex"),
            notes="First draft",
            actor=self.colleague,
        )

    def counts(self, review):
        return {
            "questions": review.research_questions.count(),
            "criteria": review.selectioncriteria_set.count(),
            "sessions": review.searchsession_set.count(),
            "keywords": review.keywords.count(),
            "quality": (review.qualityquestion_set.count(), review.qualityanswer_set.count()),
            "fields": review.dataextractionfield_set.count(),
            "articles": review.article_set.count(),
            "assessments": QualityAssessment.objects.filter(article__review=review).count(),
            "extractions": DataExtraction.objects.filter(article__review=review).count(),
            "checklist": review.checklist_items.count(),
            "threats": list(review.threats.values_list("title", "category", "mitigation")),
            "manuscripts": [
                (version.manuscript.name, version.number, version.file.filename, version.notes, version.created_by_id)
                for version in ManuscriptVersion.objects.filter(manuscript__review=review).select_related(
                    "manuscript", "file"
                )
            ],
            "test_set": review.test_set.count(),
            "runs": review.screening_runs.count(),
            "results": ScreeningResult.objects.filter(run__review=review).count(),
            "decisions": review.decisions.count(),
            "sources": sorted(review.sources.values_list("name", flat=True)),
        }


class TestBackups(ReviewBackupsTestCase):
    def test_a_backup_holds_the_review_its_pdfs_and_its_manuscripts(self):
        backup = review_backups.create_backup(review=self.review, actor=self.owner)
        self.assertEqual((2, self.owner), (backup.studies, backup.created_by))
        self.assertTrue(backup.file.filename.startswith(f"{self.review.name}-"))
        with backup.file.open() as handle, tarfile.open(fileobj=io.BytesIO(handle.read())) as archive:
            names = archive.getnames()
        self.assertIn("review.json", names)
        self.assertIn("manifest.json", names)
        files = [name for name in names if name.startswith("files/reviews/")]
        self.assertEqual((2, 1), (len(files), len([name for name in files if "/manuscripts/" in name])))

    def test_only_the_main_author(self):
        with self.assertRaises(PermissionDenied):
            review_backups.create_backup(review=self.review, actor=self.colleague)
        with self.assertRaises(PermissionDenied):
            review_backups.list_backups(self.review, self.colleague)

    @override_settings(PARSIFAL_REVIEW_BACKUPS_KEEP=2)
    def test_the_newest_are_kept(self):
        backups = [review_backups.create_backup(review=self.review, actor=self.owner) for _ in range(3)]
        self.assertEqual([backups[2].pk, backups[1].pk], list(self.review.backups.values_list("pk", flat=True)))
        self.assertFalse(StoredFile.objects.filter(pk=backups[0].file_id).exists())

    def test_upload_checks_the_file(self):
        backup = review_backups.create_backup(review=self.review, actor=self.owner)
        with backup.file.open() as handle:
            content = handle.read()
        uploaded = review_backups.upload_backup(
            review=self.review, actor=self.owner, filename="x.tar.gz", content=content
        )
        self.assertEqual(("Uploaded", 2, "x.tar.gz"), (uploaded.note, uploaded.studies, uploaded.file.filename))
        with self.assertRaisesMessage(ValidationError, "not a backup of a review"):
            review_backups.upload_backup(review=self.review, actor=self.owner, filename="x", content=b"nope")
        damaged = io.BytesIO()
        with tarfile.open(fileobj=io.BytesIO(content)) as source, tarfile.open(fileobj=damaged, mode="w:gz") as target:
            for member in source.getmembers():
                data = source.extractfile(member).read()
                if member.name == "review.json":
                    data = data.replace(b"A study", b"B study")
                target.addfile(member, io.BytesIO(data))
        with self.assertRaisesMessage(ValidationError, "damaged"):
            review_backups.upload_backup(
                review=self.review, actor=self.owner, filename="x", content=damaged.getvalue()
            )


class TestImport(ReviewBackupsTestCase):
    def import_backup(self, actor):
        backup = review_backups.create_backup(review=self.review, actor=self.owner)
        with backup.file.open() as handle:
            return review_backups.import_review(actor=actor, content=handle.read())

    def test_a_new_review_with_everything(self):
        newcomer = UserFactory(username="newcomer")
        copy = self.import_backup(newcomer)
        self.assertNotEqual(self.review.pk, copy.pk)
        self.assertEqual((newcomer, self.review.name, "Why"), (copy.author, copy.name, copy.objective))
        self.assertEqual(self.counts(self.review), self.counts(copy))
        with self.subTest(msg="references point to the copy's own objects"):
            self.assertEqual("Full text missing", copy.prisma_not_retrieved.description)
            self.assertEqual(copy, copy.prisma_not_retrieved.review)
            child = copy.research_questions.get(question="RQ1.1")
            self.assertEqual(copy.research_questions.get(question="RQ1"), child.parent_question)
            self.assertEqual("agent", copy.keywords.get(description="bot").synonym_of.description)
            study = copy.article_set.get(title="A study")
            self.assertEqual(copy, study.found_via.review)
            self.assertEqual(study, copy.test_set.get().matched_article)
            self.assertEqual(
                ["Brazil"], [v.value for v in DataExtraction.objects.get(article=study).select_values.all()]
            )
            self.assertEqual(copy, copy.article_set.get(title="Out").selection_criteria.review)
        with self.subTest(msg="the PDF is copied under the copy"):
            self.assertTrue(study.pdf.key.startswith(f"reviews/{copy.pk}/"))
            self.assertNotEqual(Article.objects.get(pk=self.study.pk).pdf.key, study.pdf.key)
            with study.pdf.open() as handle:
                self.assertEqual(PDF, handle.read())
        with self.subTest(msg="the manuscripts' files are copied under the copy"):
            version = ManuscriptVersion.objects.get(manuscript__review=copy)
            self.assertTrue(version.file.key.startswith(f"reviews/{copy.pk}/manuscripts/"))
            self.assertTrue(version.file.key.endswith(".tex"))
            with version.file.open() as handle:
                self.assertEqual(b"\\section{Intro}", handle.read())
        with self.subTest(msg="people by username; the agent as a new agent of the importer, without keys"):
            self.assertIn(self.colleague, copy.co_authors.all())
            decision = copy.decisions.get(stage="full_text")
            self.assertEqual((self.colleague, self.decided_at), (decision.user, decision.decided_at))
            agent = Agent.objects.get(owner=newcomer)
            self.assertNotEqual(self.agent.agent.user, agent.user)
            self.assertEqual("agent-jev-2", agent.user.username)
            self.assertEqual("Jev", agent.name)
            self.assertFalse(agent.user.api_tokens.exists())
            self.assertEqual(agent.user, copy.decisions.get(stage="title_abstract").user)
        with self.subTest(msg="AI runs point to the copy's criteria, source and runs"):
            run = copy.screening_runs.get()
            self.assertEqual(agent.user, run.reviewer)
            criteria = copy.selectioncriteria_set
            self.assertEqual(criteria.get(description="Not in English").pk, run.parameters["criteria"][0]["id"])
            self.assertEqual([criteria.get(description="Full text missing").pk], run.parameters["skipped_criteria"])
            self.assertEqual(copy.sources.get(name="Scopus").pk, run.parameters["source_id"])
            result = ScreeningResult.objects.get(run=run)
            self.assertEqual(run.pk, result.previous_decision["run_id"])
            self.assertEqual(criteria.get(description="Not in English").pk, result.previous_decision["criteria_id"])
            self.assertEqual(run, copy.decisions.get(stage="title_abstract").run)
        with self.subTest(msg="default sources are shared, custom ones copied"):
            self.assertEqual(self.scopus, copy.sources.get(name="Scopus"))
            self.assertNotEqual(self.custom, copy.sources.get(name="Our own list"))
        self.assertEqual(f"{self.review.name}-1", self.import_backup(newcomer).name)

    def test_a_backup_with_classification_facets_still_imports(self):
        """Backups made before the facets were removed hold them: they are left out."""
        backup = review_backups.create_backup(review=self.review, actor=self.owner)
        with backup.file.open() as handle:
            content = handle.read()
        older = io.BytesIO()
        with tarfile.open(fileobj=io.BytesIO(content)) as source, tarfile.open(fileobj=older, mode="w:gz") as target:
            members = {member.name: (member, source.extractfile(member).read()) for member in source.getmembers()}
            data = json.loads(members["review.json"][1])
            data["facets"] = [{"id": 1, "review_id": data["review"]["id"], "name": "Type", "multiple": False}]
            data["categories"] = [{"id": 1, "facet_id": 1, "name": "Tool"}]
            data["classifications"] = [{"id": 1, "article_id": data["articles"][0]["id"], "category_id": 1}]
            payload = json.dumps(data).encode()
            manifest = json.loads(members["manifest.json"][1])
            manifest["review.json"] = hashlib.sha256(payload).hexdigest()
            for name, (member, body) in members.items():
                body = {"review.json": payload, "manifest.json": json.dumps(manifest).encode()}.get(name, body)
                member.size = len(body)
                target.addfile(member, io.BytesIO(body))
        copy = review_backups.import_review(actor=self.owner, content=older.getvalue())
        self.assertEqual(self.counts(self.review), self.counts(copy))

    def test_someone_without_an_account_gets_an_inactive_one(self):
        backup = review_backups.create_backup(review=self.review, actor=self.owner)
        with backup.file.open() as handle:
            content = handle.read()
        self.colleague.delete()  # as in another Parsifal, where nobody is called "colleague"
        copy = review_backups.import_review(actor=self.owner, content=content)
        person = User.objects.get(username="colleague")
        self.assertFalse(person.is_active)
        self.assertFalse(person.has_usable_password())
        self.assertEqual(person, copy.decisions.get(stage="full_text").user)

    def test_the_history_comes_with_the_review(self):
        history.record(
            self.review,
            ReviewEvent.SELECTION,
            history.CHANGED,
            "Accepted a study",
            articles=[self.study],
            actor=self.colleague,
        )
        before = list(self.review.events.order_by("pk").values_list("summary", flat=True))
        copy = self.import_backup(UserFactory(username="newcomer"))
        events = list(copy.events.order_by("pk"))
        self.assertEqual(
            [*before, f"Created the review from a backup of “{self.review.title}”"],
            [event.summary for event in events],
        )
        accepted = next(event for event in events if event.summary == "Accepted a study")
        self.assertEqual(self.colleague, accepted.actor)
        self.assertEqual([copy.article_set.get(title="A study")], list(accepted.articles.all()))
        original = ReviewEvent.objects.get(summary="Accepted a study", review=self.review)
        self.assertEqual(original.created_at, accepted.created_at)
        self.assertNotEqual(original.pk, accepted.pk)

    def test_not_a_backup(self):
        with self.assertRaisesMessage(ValidationError, "not a backup of a review"):
            review_backups.import_review(actor=self.owner, content=b"nope")
        self.assertEqual(1, Review.objects.count())


class TestRestore(ReviewBackupsTestCase):
    def test_the_review_back_as_it_was(self):
        backup = review_backups.create_backup(review=self.review, actor=self.owner)
        before = self.counts(self.review)
        token = self.agent.token
        Article.objects.filter(pk=self.rejected.pk).delete()
        SelectionCriteriaFactory(review=self.review, criteria_type="E", description="Added later")
        self.review.objective = "Changed"
        self.review.save()
        review_backups.restore_backup(review=self.review, actor=self.owner, backup_id=backup.pk)
        self.review.refresh_from_db()
        self.assertEqual(before, self.counts(self.review))
        self.assertEqual("Why", self.review.objective)
        self.assertEqual("Full text missing", self.review.prisma_not_retrieved.description)
        with self.subTest(msg="the agent and its key stay"):
            agent = Agent.objects.get(owner=self.owner)
            self.assertEqual(self.agent.agent.pk, agent.pk)
            self.assertTrue(agent.user.api_tokens.filter(pk=token.pk).exists())
            self.assertEqual(agent.user, self.review.decisions.get(stage="title_abstract").user)
        with self.subTest(msg="what was there before is backed up first"):
            notes = list(self.review.backups.values_list("note", flat=True))
            self.assertEqual(f"Before restoring {backup.file.filename}", notes[0])
        with self.subTest(msg="the study's PDF is there"):
            with self.review.article_set.get(title="A study").pdf.open() as handle:
                self.assertEqual(PDF, handle.read())
        self.assertEqual(2, ReviewBackup.objects.filter(review=self.review).count())

    def test_the_history_stays_and_points_to_the_studies_again(self):
        event = history.record(
            self.review,
            ReviewEvent.SELECTION,
            history.CHANGED,
            "Accepted a study",
            articles=[self.study],
            actor=self.colleague,
        )
        backup = review_backups.create_backup(review=self.review, actor=self.owner)
        history.record(self.review, ReviewEvent.PLANNING, history.ADDED, "Added a criterion", actor=self.owner)
        review_backups.restore_backup(review=self.review, actor=self.owner, backup_id=backup.pk)
        summaries = list(self.review.events.order_by("-pk").values_list("summary", flat=True)[:4])
        self.assertEqual(f"Restored the backup “{backup.file.filename}”", summaries[0])
        self.assertTrue(summaries[1].startswith("Backed up the review (2 studies): Before restoring"))
        self.assertEqual("Added a criterion", summaries[2])
        self.assertEqual([self.review.article_set.get(title="A study")], list(event.articles.all()))

    def test_a_backup_file_from_elsewhere_leaves_the_studies_out(self):
        event = history.record(
            self.review, ReviewEvent.SELECTION, history.CHANGED, "Accepted a study", articles=[self.study]
        )
        backup = review_backups.create_backup(review=self.review, actor=self.owner)
        with backup.file.open() as handle:
            uploaded = review_backups.upload_backup(
                review=self.review, actor=self.owner, filename="elsewhere.tar.gz", content=handle.read()
            )
        review_backups.restore_backup(review=self.review, actor=self.owner, backup_id=uploaded.pk)
        self.assertTrue(ReviewEvent.objects.filter(pk=event.pk).exists())
        self.assertFalse(event.articles.exists())

    def test_only_the_main_author(self):
        backup = review_backups.create_backup(review=self.review, actor=self.owner)
        with self.assertRaises(PermissionDenied):
            review_backups.restore_backup(review=self.review, actor=self.colleague, backup_id=backup.pk)
