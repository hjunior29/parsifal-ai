from datetime import date, datetime

from ninja import Schema

from parsifal.api.v1.schemas.common import OptionalDate


class CollectionOut(Schema):
    """A snowballing collection: the references (backward) or citations (forward) of a seed, from one BibTeX file."""

    id: int
    seed_id: int
    seed_title: str | None = None
    direction: str  # backward or forward
    iteration: int  # the seed's plus one; the studies found by the search are iteration 0
    tool: str  # where the file was exported from
    collected_at: date | None = None
    entries: int  # entries in the file: the records identified
    already_in_review: int  # entries the review had already: counted, not added
    studies: int  # the studies it brought in, still in the review
    created_by: str | None = None
    created_at: datetime

    @staticmethod
    def resolve_seed_title(obj):
        return obj.seed.title

    @staticmethod
    def resolve_studies(obj):
        return obj.studies_count if hasattr(obj, "studies_count") else obj.studies.count()

    @staticmethod
    def resolve_created_by(obj):
        return obj.created_by.username if obj.created_by else None


class CollectionIn(Schema):
    seed_id: int  # an included study: accepted, with a decision at the full text
    direction: str  # backward (the seed's references) or forward (the studies citing it)
    tool: str  # Scopus, Web of Science, Google Scholar…
    bibtex: str = ""  # the exported entries; empty: the tool listed none
    collected_at: OptionalDate = None  # today when not given
    source_id: int | None = None  # the snowballing source to add the studies to; when the review has several


class CollectionImportOut(Schema):
    collection: CollectionOut
    imported: int  # new studies, unclassified, to screen
    failed: int
    warnings: list[str]
    article_ids: list[int]


class SeedOut(Schema):
    article_id: int
    title: str | None = None
    year: str | None = None
    included: bool  # false: no longer included, shown for its collections
    collections: list[CollectionOut]


class IterationOut(Schema):
    iteration: int
    seeds: list[SeedOut]  # the studies included in the iteration before (by the search, for the first)
    collections: int
    studies: int  # the studies its collections brought in
    included: int
    rejected: int
    pending: int  # still to be decided
    ended: bool  # every seed collected, nothing to decide, and none included or the protocol's last iteration


class SnowballingOut(Schema):
    enabled: bool  # the protocol has snowballing (Planning)
    directions: list[str]  # the protocol's: backward, forward or both
    max_iterations: int | None = None  # the protocol's; null: until an iteration includes no new study
    source_id: int | None = None  # the review's snowballing source, when it has one
    iterations: list[IterationOut]
