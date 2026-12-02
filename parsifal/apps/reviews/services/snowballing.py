"""
Conducting phase, snowballing (Wohlin 2014 §3; Wohlin et al. 2022 §5): the references (backward) and the citations
(forward) of each included study, the seed, collected from a BibTeX file exported from a database. Each collection
keeps its seed, direction, iteration, tool and date. The entries already in the review are only counted (they were
examined already); the others become studies of the review's snowballing source, screened like any other. The
protocol decides whether the review has it, in which directions and for how many iterations (Planning; the
``snowballing*`` fields of the review).
"""

import datetime
from collections import Counter

from django.db import transaction
from django.db.models import Count, Exists, Max, OuterRef
from django.utils import timezone

from parsifal.apps.core.exceptions import Conflict, ValidationError
from parsifal.apps.reviews.models import Article, Review, ReviewEvent, SearchSession, SnowballCollection, StudyDecision
from parsifal.apps.reviews.services import history, mapping, protocol, search, studies
from parsifal.apps.reviews.services._common import check_length, get_child, require

DIRECTIONS = dict(SnowballCollection.DIRECTIONS)
SOURCE_NAME = "Snowballing"  # the source created for the studies when the review has none searched by snowballing


def directions(review):
    """The directions the protocol collects, in the order the page shows them."""
    if review.snowballing_directions == Review.BOTH_DIRECTIONS:
        return [SnowballCollection.BACKWARD, SnowballCollection.FORWARD]
    return [review.snowballing_directions]


def check_protocol(review):
    """
    The protocol's snowballing (``review`` with its new values, not saved yet) agrees with the collections the review
    has: it stays on while there is any, keeps their directions and reaches their iterations.
    """
    collections = review.snowball_collections.all()
    if not collections.exists():
        return
    if not review.snowballing:
        raise ValidationError(
            "The review has snowballing collections: delete them on the Snowballing tab before turning it off.",
            field="snowballing",
        )
    outside = collections.exclude(direction__in=directions(review)).first()
    if outside:
        raise ValidationError(
            f"The review has {outside.direction} collections: delete them on the Snowballing tab first.",
            field="snowballing_directions",
        )
    last = collections.aggregate(last=Max("iteration"))["last"]
    if review.snowballing_iterations and last > review.snowballing_iterations:
        raise ValidationError(
            f"The review has collections of iteration {last}: the protocol cannot stop before it.",
            field="snowballing_iterations",
        )


def protocol_text(review):
    """The protocol's snowballing in one sentence (the report, the protocol as Markdown); "" when it has none."""
    if not review.snowballing:
        return ""
    what = {
        Review.BOTH_DIRECTIONS: "Backward and forward snowballing",
        SnowballCollection.BACKWARD: "Backward snowballing (the references)",
        SnowballCollection.FORWARD: "Forward snowballing (the citations)",
    }[review.snowballing_directions]
    limit = review.snowballing_iterations
    until = f"for {history.plural(limit, 'iteration')}" if limit else "until an iteration includes no new study"
    return f"{what} of the included studies, {until}."


def included(review):
    """The studies included, which are the seeds: accepted, with a decision at the full text (Wohlin 2014 §3.2)."""
    at_full_text = StudyDecision.objects.filter(article=OuterRef("pk"), stage=StudyDecision.FULL_TEXT)
    return review.article_set.filter(status=Article.ACCEPTED).filter(Exists(at_full_text))


def iteration_of(article):
    """The iteration that found a study: its collection's, or 0 for one found by the search."""
    return article.snowball_collection.iteration if article.snowball_collection_id else 0


def sources(review):
    """The review's sources searched by snowballing (Search tab)."""
    searched = review.searchsession_set.filter(search_type=SearchSession.SNOWBALLING).values("source_id")
    return review.sources.filter(pk__in=searched).order_by("name")


def target_source(review, source_id=None):
    """
    The source that receives the studies of a collection: ``source_id``, one of the review's sources searched by
    snowballing; else the only one. When the review has none, one named "Snowballing" is created.
    """
    candidates = sources(review)
    if source_id not in (None, "", 0, "0"):
        source = get_child(review.sources, source_id, label="Source")
        if not candidates.filter(pk=source.pk).exists():
            raise ValidationError(
                f"{source.name} is not searched by snowballing: document its search type as snowballing first.",
                field="source_id",
            )
        return source
    found = list(candidates[:2])
    if len(found) > 1:
        raise ValidationError(
            "The review has several sources searched by snowballing: say which one gets the studies (source_id).",
            field="source_id",
        )
    if found:
        return found[0]
    source = protocol.create_source(review=review, name=SOURCE_NAME)
    search.update_source_search(review=review, source_id=source.pk, search_type=SearchSession.SNOWBALLING)
    return source


def get_seed(review, seed_id):
    seed = get_child(review.article_set.select_related("snowball_collection"), seed_id, label="Study")
    if not included(review).filter(pk=seed.pk).exists():
        raise ValidationError(
            f"“{seed.title}” is not included: a seed is a study accepted with a decision at the full text.",
            field="seed_id",
        )
    return seed


def clean_direction(direction):
    if direction not in DIRECTIONS:
        raise ValidationError(
            "direction must be backward (the seed's references) or forward (the studies citing it).", field="direction"
        )
    return direction


def _date(value):
    if value in (None, ""):
        return timezone.localdate()
    if isinstance(value, datetime.date):
        return value
    try:
        return datetime.date.fromisoformat(str(value))
    except ValueError:
        raise ValidationError("collected_at must be an ISO date (YYYY-MM-DD).", field="collected_at")


class _Examined:
    """
    What the review has already examined, to tell an entry seen before (Wohlin 2014 §3.2.1): any study of the review,
    whatever its status, with the rules of ``studies.duplicate_report``. The same DOI is the same publication; the
    same title too, unless both have a DOI and they differ.
    """

    def __init__(self, review):
        self.dois, self.titles = set(), {}
        for doi, title in review.article_set.values_list("doi", "title"):
            self.add(doi, title)

    def add(self, doi, title):
        doi, key = studies.normalize_doi(doi), studies.title_key(title)
        if doi:
            self.dois.add(doi)
        if key:
            self.titles.setdefault(key, set()).add(doi)

    def has(self, doi, title):
        doi, key = studies.normalize_doi(doi), studies.title_key(title)
        if doi and doi in self.dois:
            return True
        others = self.titles.get(key) if key else None
        return bool(others) and (doi is None or None in others)


def _empty(content):
    if content is None:
        return True
    return isinstance(content, (str, bytes)) and not content.strip()


@transaction.atomic
def import_collection(
    *, review, seed_id, direction, tool, content=None, collected_at=None, source_id=None, actor=None
):
    """
    A collection: the BibTeX file of the references (backward) or the citations (forward) of ``seed_id``, exported
    from ``tool`` on ``collected_at`` (today when not given; PRISMA 2020 item 6). An entry the review has already (any
    status) is only counted; each of the others becomes a study of the snowballing source (``target_source``),
    unclassified. No content: the tool listed none. Returns ``(collection, ImportResult)``.
    """
    if not review.snowballing:
        raise ValidationError("Snowballing is not in the protocol: turn it on in Planning.", field="snowballing")
    seed = get_seed(review, seed_id)
    direction = clean_direction(direction)
    if direction not in directions(review):
        raise ValidationError(
            f"The protocol's snowballing is {review.get_snowballing_directions_display().lower()}.", field="direction"
        )
    iteration = iteration_of(seed) + 1
    limit = review.snowballing_iterations
    if limit and iteration > limit:
        raise ValidationError(
            f"The protocol stops at iteration {limit}: a collection of “{seed.title}” would be iteration {iteration}.",
            field="seed_id",
        )
    tool = check_length(require(tool, field="tool").strip(), 100, field="tool")
    collected_at = _date(collected_at)
    parsed = studies.ParseResult(entries=[]) if _empty(content) else studies.parse_bibtex_detailed(content)
    source = target_source(review, source_id)
    found_via = review.searchsession_set.filter(source=source).first()
    collection = SnowballCollection.objects.create(
        review=review,
        seed=seed,
        direction=direction,
        iteration=iteration,
        tool=tool,
        collected_at=collected_at,
        entries=len(parsed.entries),
        created_by=actor,
    )
    examined = _Examined(review)
    result = studies.ImportResult(failed=parsed.unreadable, warnings=list(parsed.warnings))
    for entry in parsed.entries:
        article = studies.article_from_entry(entry, review=review, source=source, warnings=result.warnings)
        if examined.has(article.doi, article.title):
            collection.already_in_review += 1
            continue
        try:
            article.created_by = actor
            article.found_via = found_via
            article.snowball_collection = collection
            article.save()
        except Exception as error:
            result.failed += 1
            result.warnings.append(f"{entry.get('ID', '<no key>')}: skipped ({error}).")
            continue
        examined.add(article.doi, article.title)
        result.imported += 1
        result.articles.append(article)
    collection.save(update_fields=["already_in_review"])
    summary = (
        f"Imported {history.studies(result.imported)} by {direction} snowballing from {history.quote(seed.title)}"
        f" ({collection.tool}: {history.plural(collection.entries, 'entry', 'entries')},"
        f" {collection.already_in_review} already in the review)"
    )
    history.record(
        review,
        ReviewEvent.STUDIES,
        history.ADDED,
        summary,
        subject="snowball_collection",
        subject_id=collection.pk,
        articles=result.articles,
        actor=actor,
    )
    if result.imported:
        mapping.refresh_matches(review)
    return collection, result


def list_collections(review, *, seed_id=None, direction=None, iteration=None):
    """The review's collections, in the order they were made within each iteration, with their studies counted."""
    queryset = review.snowball_collections.select_related("seed", "created_by").annotate(
        studies_count=Count("studies")
    )
    if seed_id is not None:
        queryset = queryset.filter(seed_id=seed_id)
    if direction:
        queryset = queryset.filter(direction=clean_direction(direction))
    if iteration is not None:
        queryset = queryset.filter(iteration=iteration)
    return queryset.order_by("iteration", "pk")


def get_collection(review, collection_id):
    return get_child(list_collections(review), collection_id, label="Snowballing collection")


@transaction.atomic
def delete_collection(*, review, collection_id, actor=None):
    """
    Delete a collection and the studies it brought in, e.g. after importing the wrong file: only while none of them
    has been screened (all unclassified, without a decision).
    """
    collection = get_collection(review, collection_id)
    found = collection.studies.all()
    screened = (
        found.exclude(status=Article.UNCLASSIFIED).count()
        + found.filter(status=Article.UNCLASSIFIED, decisions__isnull=False).distinct().count()
    )
    if screened:
        raise Conflict(
            f"{history.studies(screened)} of this collection {'has' if screened == 1 else 'have'} been screened "
            "already: the collection cannot be deleted."
        )
    titles = sorted(found.values_list("title", flat=True), key=lambda title: title or "")
    summary = (
        f"Deleted the {collection.direction} snowballing collection of {history.quote(collection.seed.title)}"
        f" ({collection.tool})"
    )
    if titles:
        summary += f" and its {history.studies(len(titles))}"
    history.record(
        review,
        ReviewEvent.STUDIES,
        history.REMOVED,
        summary,
        subject="snowball_collection",
        items=[title or "(no title)" for title in titles],
        actor=actor,
    )
    found.delete()
    collection.delete()
    mapping.refresh_matches(review)


def overview(review):
    """
    The snowballing by iteration (Wohlin 2014 §3.2 and Figure 1): iteration n starts from the studies included that
    were found in iteration n − 1 (by the search, for the first), each seed with its collections. A seed no longer
    included still shows when it has collections. Each iteration also says what it found: its studies, how many were
    included, rejected or are still to be decided. One that collected every seed in the protocol's directions, with
    nothing left to decide, ends the snowballing (``ended``) when it included none or is the protocol's last one;
    the iterations after the last show only when they have collections.
    """
    allowed, limit = directions(review), review.snowballing_iterations
    collections = list(list_collections(review))
    by_seed = {}
    for collection in collections:
        by_seed.setdefault(collection.seed_id, []).append(collection)
    seeds = {
        article.pk: article
        for article in included(review).select_related("snowball_collection").order_by("title", "pk")
    }
    included_ids = set(seeds)
    for collection in collections:
        seeds.setdefault(collection.seed_id, collection.seed)
    by_iteration = {}
    for article in seeds.values():
        iteration = by_seed[article.pk][0].iteration if article.pk in by_seed else iteration_of(article) + 1
        if limit and iteration > limit and article.pk not in by_seed:
            continue
        by_iteration.setdefault(iteration, []).append(
            {
                "article": article,
                "included": article.pk in included_ids,
                "collections": by_seed.get(article.pk, []),
            }
        )
    found = Counter()
    for iteration, status, pk in review.article_set.filter(snowball_collection__isnull=False).values_list(
        "snowball_collection__iteration", "status", "pk"
    ):
        found[iteration, "studies"] += 1
        if pk in included_ids:
            found[iteration, "included"] += 1
        elif status == Article.REJECTED:
            found[iteration, "rejected"] += 1
        elif status != Article.DUPLICATED:
            found[iteration, "pending"] += 1
    iterations = []
    for iteration in sorted(by_iteration):
        rows = sorted(
            by_iteration[iteration], key=lambda row: ((row["article"].title or "").lower(), row["article"].pk)
        )
        counts = {key: found[iteration, key] for key in ("studies", "included", "rejected", "pending")}
        collected = sum(len(row["collections"]) for row in rows)
        every = all({c.direction for c in row["collections"]} >= set(allowed) for row in rows if row["included"])
        last = bool(limit) and iteration >= limit
        iterations.append(
            {
                "iteration": iteration,
                "seeds": rows,
                "collections": collected,
                **counts,
                # Every seed collected, everything found decided, and nothing included or no next iteration.
                "ended": bool(collected) and every and not counts["pending"] and (not counts["included"] or last),
            }
        )
    snowballing = list(sources(review)[:2])
    return {
        "enabled": review.snowballing,
        "directions": allowed,
        "max_iterations": limit,
        "source_id": snowballing[0].pk if len(snowballing) == 1 else None,
        "iterations": iterations,
    }
