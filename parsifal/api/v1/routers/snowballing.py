"""
Snowballing (Wohlin 2014): the references and citations of the included studies, collected from BibTeX files
exported from a database, one per seed and direction. The new entries become studies of the snowballing source,
screened like the others; the ones the review had already are only counted.
"""

from datetime import date

from ninja import File, Form, Router
from ninja.files import UploadedFile

from parsifal.api.deps import get_review
from parsifal.api.v1.schemas.snowballing import CollectionImportOut, CollectionIn, CollectionOut, SnowballingOut
from parsifal.apps.reviews.services import snowballing

router = Router(tags=["snowballing"])


@router.get("/reviews/{int:review_id}/snowballing/seeds", response=SnowballingOut, operation_id="snowballing_seeds")
def snowballing_seeds(request, review_id: int):
    """
    The snowballing by iteration: the seeds of each (the studies included in the iteration before; the search's for
    the first), each with its collections in both directions, and what the iteration found: studies, included,
    rejected, still to decide. ``ended``: both directions of every seed collected, nothing left to decide and none
    included — the snowballing ends there.
    """
    review = get_review(request, review_id)
    result = snowballing.overview(review)
    for iteration in result["iterations"]:
        iteration["seeds"] = [
            dict(
                article_id=row["article"].pk,
                title=row["article"].title,
                year=row["article"].year,
                included=row["included"],
                collections=row["collections"],
            )
            for row in iteration["seeds"]
        ]
    return result


@router.get(
    "/reviews/{int:review_id}/snowballing/collections",
    response=list[CollectionOut],
    operation_id="snowballing_collections_list",
)
def snowballing_collections_list(
    request, review_id: int, seed_id: int | None = None, direction: str | None = None, iteration: int | None = None
):
    """The collections, by iteration and in the order they were made; filtered by seed, direction or iteration."""
    review = get_review(request, review_id)
    return list(snowballing.list_collections(review, seed_id=seed_id, direction=direction, iteration=iteration))


def _import_out(collection, result):
    return {
        "collection": collection,
        "imported": result.imported,
        "failed": result.failed,
        "warnings": result.warnings,
        "article_ids": [article.pk for article in result.articles],
    }


@router.post(
    "/reviews/{int:review_id}/snowballing/collections",
    response={201: CollectionImportOut},
    operation_id="snowballing_collections_import",
)
def snowballing_collections_import(request, review_id: int, payload: CollectionIn):
    """
    Import the BibTeX of the references (backward) or citations (forward) of a seed, exported from ``tool``. Entries
    the review has already (any status) are only counted; the others become unclassified studies of the snowballing
    source (created, named "Snowballing", when the review has none). An empty ``bibtex``: the tool listed none.
    """
    review = get_review(request, review_id)
    data = payload.dict()
    collection, result = snowballing.import_collection(
        review=review, content=data.pop("bibtex"), actor=request.auth, **data
    )
    return 201, _import_out(snowballing.get_collection(review, collection.pk), result)


@router.post(
    "/reviews/{int:review_id}/snowballing/collections/file",
    response={201: CollectionImportOut},
    operation_id="snowballing_collections_import_file",
)
def snowballing_collections_import_file(
    request,
    review_id: int,
    seed_id: Form[int],
    direction: Form[str],
    tool: Form[str],
    file: File[UploadedFile],
    collected_at: Form[date | None] = None,
    source_id: Form[int | None] = None,
):
    """The same with a .bib file (multipart form)."""
    review = get_review(request, review_id)
    collection, result = snowballing.import_collection(
        review=review,
        seed_id=seed_id,
        direction=direction,
        tool=tool,
        content=file.read(),
        collected_at=collected_at,
        source_id=source_id,
        actor=request.auth,
    )
    return 201, _import_out(snowballing.get_collection(review, collection.pk), result)


@router.delete(
    "/reviews/{int:review_id}/snowballing/collections/{int:collection_id}",
    response={204: None},
    operation_id="snowballing_collections_delete",
)
def snowballing_collections_delete(request, review_id: int, collection_id: int):
    """Delete a collection and the studies it brought in, while none of them has been screened (409 otherwise)."""
    review = get_review(request, review_id)
    snowballing.delete_collection(review=review, collection_id=collection_id, actor=request.auth)
    return 204, None
