"""
Data extraction: form fields with lookup values and the per-article extracted values, each with its evidence (where
the study supports it). A study's extraction is done only when every value it has comes with its evidence. The
extracted data can be deleted without touching the form (``clear_values``), so the fields keep their ids.
"""

from django.db import transaction

from parsifal.apps.core.exceptions import ValidationError
from parsifal.apps.reviews.models import DataExtraction, DataExtractionField, DataExtractionLookup, ReviewEvent
from parsifal.apps.reviews.services import history
from parsifal.apps.reviews.services._common import check_length, get_child, get_children, reorder, require

FIELD_TYPES = dict(DataExtractionField.FIELD_TYPES)
EVIDENCE_MAX_LENGTH = 4000

# What the History records of the data extraction form (the web views of Planning record the same).
FIELD = history.Kind(
    "data extraction field", ReviewEvent.PLANNING, ("description", "field_type"), labels=(("field_type", "Type"),)
)


def options_of(field):
    return list(field.dataextractionlookup_set.order_by("value").values_list("value", flat=True))


def options_change(before, after):
    """The options of a field, as a change: those added and those removed (a field may have many)."""
    added = [value for value in after if value not in before]
    removed = [value for value in before if value not in after]
    if not added and not removed:
        return []
    return [history.change("Options", "\n".join(removed), "\n".join(added), "options")]


def record_field_changed(review, field, tracker, options_before, cleared=0):
    """``cleared``: the studies whose values were cleared, the type having changed."""
    changes = options_change(options_before, options_of(field))
    if cleared:
        changes.append(history.change("Values extracted", f"{history.studies(cleared)}", "cleared", "values"))
    return FIELD.changed(review, tracker, changes=changes)


def _validate_field_type(field_type):
    if field_type not in FIELD_TYPES:
        raise ValidationError(f"field_type must be one of {sorted(FIELD_TYPES)}.", field="field_type")
    return field_type


def _clean_lookup_values(lookup_values):
    cleaned = []
    for value in lookup_values or ():
        value = (value or "").strip()
        if value and value not in cleaned:
            check_length(value, 1000, field="lookup_values")
            cleaned.append(value)
    return cleaned


@transaction.atomic
def add_field(*, review, description, field_type, lookup_values=()):
    require(description, field="description")
    check_length(description, 255, field="description")
    field = DataExtractionField.objects.create(
        review=review,
        description=description,
        field_type=_validate_field_type(field_type),
        order=review.dataextractionfield_set.count(),
    )
    _sync_lookups(field, lookup_values)
    FIELD.added(review, field, changes=options_change([], options_of(field)))
    return field


@transaction.atomic
def update_field(*, review, field_id, description=None, field_type=None, lookup_values=None):
    field = get_child(review.dataextractionfield_set, field_id, label="Data extraction field")
    tracker, options, cleared = FIELD.track(field), options_of(field), 0
    if description is not None:
        require(description, field="description")
        field.description = check_length(description, 255, field="description")
    if field_type is not None and field_type != field.field_type:
        _validate_field_type(field_type)
        cleared = field.dataextraction_set.count()
        # Values recorded under the old type are meaningless for the new one.
        for extraction in field.dataextraction_set.all():
            extraction.value = ""
            extraction.select_values.clear()
            extraction.save(update_fields=["value"])
        field.field_type = field_type
    field.save()
    if lookup_values is not None or not field.is_select_field():
        _sync_lookups(field, lookup_values)
    record_field_changed(review, field, tracker, options, cleared)
    return field


def _sync_lookups(field, lookup_values):
    if not field.is_select_field():
        field.dataextractionlookup_set.all().delete()
        return
    wanted = _clean_lookup_values(lookup_values)
    field.dataextractionlookup_set.exclude(value__in=wanted).delete()
    existing = set(field.dataextractionlookup_set.values_list("value", flat=True))
    for value in wanted:
        if value not in existing:
            DataExtractionLookup.objects.create(field=field, value=value)


def record_field_removed(review, field):
    FIELD.removed(review, field, changes=options_change(options_of(field), []))


def remove_field(*, review, field_id):
    field = get_child(review.dataextractionfield_set, field_id, label="Data extraction field")
    record_field_removed(review, field)
    field.delete()


def reorder_fields(*, review, ordered_ids):
    before = FIELD.order(review.dataextractionfield_set)
    fields = reorder(review.dataextractionfield_set, ordered_ids, label="Data extraction field")
    FIELD.reordered(review, review.dataextractionfield_set, before)
    return fields


def _get_article_and_field(review, article_id, field_id):
    article = get_child(review.article_set, article_id, label="Article")
    field = get_child(review.dataextractionfield_set, field_id, label="Data extraction field")
    return article, field


def _clean_evidence(evidence):
    return check_length((evidence or "").strip(), EVIDENCE_MAX_LENGTH, field="evidence")


@transaction.atomic
def set_value(*, review, article_id, field_id, value=None, values=None, evidence=None, actor=None):
    """
    Set the extracted value of ``field`` for ``article``, and its evidence when ``evidence`` is given (None leaves it
    as it is).

    ``value`` is a string for boolean/string/float/integer/date fields (coerced by the field type) or a
    lookup id for select-one fields; ``values`` is the full list of lookup ids for select-many fields
    (set semantics: the list replaces whatever was selected before).
    """
    article, field = _get_article_and_field(review, article_id, field_id)
    extraction, _created = DataExtraction.objects.get_or_create(article=article, field=field)
    before, evidence_before = serialize_value(field, extraction), extraction.evidence
    extraction.user = actor
    if evidence is not None:
        extraction.evidence = _clean_evidence(evidence)
    if field.is_select_field():
        if field.field_type == DataExtractionField.SELECT_ONE_FIELD:
            ids = [value] if value not in (None, "") else []
        else:
            ids = list(values or [])
        lookups = get_children(field.dataextractionlookup_set, ids, label="Lookup value")
        extraction.value = ""
        extraction.save()
        extraction.select_values.set(lookups)
    else:
        try:
            extraction.set_value("" if value is None else str(value))
        except Exception as error:  # the model raises bare Exception/ValueError with a user-facing message
            raise ValidationError(str(error), field="value")
        extraction.save()
    record_value(review, article, field, before, extraction, actor, evidence_before)
    return extraction


@transaction.atomic
def set_evidence(*, review, article_id, field_id, evidence, actor=None):
    """The evidence of the value extracted for ``field`` (``evidence``: the text; empty clears it)."""
    article, field = _get_article_and_field(review, article_id, field_id)
    extraction, _created = DataExtraction.objects.get_or_create(article=article, field=field)
    before, evidence_before = serialize_value(field, extraction), extraction.evidence
    extraction.evidence = _clean_evidence(evidence)
    extraction.save(update_fields=["evidence"])
    record_value(review, article, field, before, extraction, actor, evidence_before)
    return extraction


def record_value(review, article, field, before, extraction, actor=None, evidence_before=None):
    """
    The value extracted for ``field`` went from ``before`` (``serialize_value``) to the extraction's, and its evidence
    from ``evidence_before`` (None: unchanged).
    """
    after = serialize_value(field, extraction)
    changes = []
    if history.show(before) != history.show(after):
        changes.append(history.change(field.description, before, after, "value"))
    if evidence_before is not None and evidence_before != extraction.evidence:
        changes.append(history.change("Evidence", evidence_before, extraction.evidence, "evidence"))
    if not changes:
        return
    target = f"{history.quote(field.description)} for the study {history.quote(article.title)}"
    history.record(
        review,
        ReviewEvent.EXTRACTION,
        history.CHANGED,
        f"Extracted {target}" if changes[0]["key"] == "value" else f"Changed the evidence of {target}",
        subject="data_extraction",
        changes=changes,
        articles=[article],
        actor=actor,
    )


@transaction.atomic
def toggle_select_value(*, review, article_id, field_id, lookup_id, actor=None):
    """Legacy UI semantics for select-many fields: add the lookup if absent, remove it if present."""
    article, field = _get_article_and_field(review, article_id, field_id)
    if field.field_type != DataExtractionField.SELECT_MANY_FIELD:
        raise ValidationError("toggle is only valid for select-many fields.", field="field_id")
    lookup = get_child(field.dataextractionlookup_set, lookup_id, label="Lookup value")
    extraction, _created = DataExtraction.objects.get_or_create(article=article, field=field)
    before = serialize_value(field, extraction)
    extraction.user = actor
    extraction.value = ""
    extraction.save()
    if extraction.select_values.filter(pk=lookup.pk).exists():
        extraction.select_values.remove(lookup)
    else:
        extraction.select_values.add(lookup)
    record_value(review, article, field, before, extraction, actor)
    return extraction


def has_value(extraction):
    """Whether the extraction holds a value (a text, a number, a date, an option chosen)."""
    return extraction.value not in (None, "") or bool(extraction.select_values.all())


def missing_evidence(article):
    """The fields of the study with a value but no evidence, in the order of the form."""
    extractions = article.dataextraction_set.select_related("field").prefetch_related("select_values")
    return [
        extraction.field
        for extraction in sorted(extractions, key=lambda extraction: (extraction.field.order, extraction.field.pk))
        if has_value(extraction) and not extraction.evidence.strip()
    ]


def mark_done(*, review, article_id, done=True):
    """
    Mark the study's data extraction as done, or not. Done only when every value extracted comes with its evidence.
    """
    article = get_child(review.article_set, article_id, label="Article")
    if done and not article.finished_data_extraction:
        missing = missing_evidence(article)
        if missing:
            names = ", ".join(history.quote(field.description) for field in missing)
            raise ValidationError(
                f"Give the evidence of every value before marking the study as done. Missing: {names}.",
                field="evidence",
            )
    changed = article.finished_data_extraction != bool(done)
    article.finished_data_extraction = bool(done)
    article.save(update_fields=["finished_data_extraction", "updated_at"])
    if changed:
        history.record(
            review,
            ReviewEvent.EXTRACTION,
            history.CHANGED,
            f"Marked the data extraction of the study {history.quote(article.title)} as "
            + ("done" if done else "not done"),
            subject="data_extraction",
            articles=[article],
        )
    return article


def _scope(review, ids, queryset, label, field):
    """The children ``ids`` names (None: no filter); an empty list is refused, never read as everything."""
    if ids is None:
        return None
    if not ids:
        raise ValidationError(f"{field} is empty: leave it out to take all of them.", field=field)
    return get_children(queryset, ids, label=label)


@transaction.atomic
def clear_values(*, review, article_ids=None, all_studies=False, field_ids=None, evidence_only=False, actor=None):
    """
    Delete extracted data, keeping the form and its fields: the values with their evidence, or only the evidence
    (``evidence_only``, the values stay). Of the studies ``article_ids``, or of every study with ``all_studies``
    (said, never assumed: a list that came out empty deletes nothing); of every field, or only of ``field_ids``. A
    study that loses a value or an evidence goes back to not done. Returns {"values", "evidence", "studies",
    "undone", "message"}: the values and evidence texts deleted, the studies they belonged to and how many of those
    were done.
    """
    if bool(all_studies) == (article_ids is not None):
        raise ValidationError(
            "Say whose data is deleted: article_ids, or all_studies for every study (not both).", field="article_ids"
        )
    articles = _scope(review, article_ids, review.article_set, "Article", "article_ids")
    fields = _scope(review, field_ids, review.dataextractionfield_set, "Data extraction field", "field_ids")
    extractions = DataExtraction.objects.filter(field__review=review)
    if articles is not None:
        extractions = extractions.filter(article__in=articles)
    if fields is not None:
        extractions = extractions.filter(field__in=fields)
    extractions = list(extractions.prefetch_related("select_values"))
    with_evidence = [extraction for extraction in extractions if extraction.evidence.strip()]
    if evidence_only:
        values, touched = 0, with_evidence
        DataExtraction.objects.filter(pk__in=[extraction.pk for extraction in touched]).update(evidence="")
    else:
        values = sum(1 for extraction in extractions if has_value(extraction))
        touched = [extraction for extraction in extractions if has_value(extraction) or extraction.evidence.strip()]
        DataExtraction.objects.filter(pk__in=[extraction.pk for extraction in extractions]).delete()
    study_ids = {extraction.article_id for extraction in touched}
    done = review.article_set.filter(pk__in=study_ids, finished_data_extraction=True)
    undone = done.update(finished_data_extraction=False)
    result = {"values": values, "evidence": len(with_evidence), "studies": len(study_ids), "undone": undone}
    result["message"] = _clear_message(result, evidence_only)
    if study_ids:
        history.record(
            review,
            ReviewEvent.EXTRACTION,
            history.REMOVED,
            result["message"],
            subject="data_extraction",
            items=[field.description for field in fields or ()],
            articles=study_ids,
            actor=actor,
        )
    return result


def _clear_message(result, evidence_only):
    if not result["studies"]:
        return "There was no extracted data to delete." if not evidence_only else "There was no evidence to delete."
    counts = ((result["values"], "extracted value"), (result["evidence"], "evidence text"))
    deleted = " and ".join(history.plural(count, word) for count, word in counts if count)
    text = f"Deleted {deleted} of {history.studies(result['studies'])}"
    if evidence_only:
        text += " (the values stay)"
    if result["undone"]:
        text += f"; {history.studies(result['undone'])} went back to not done"
    return text + "."


def extraction_list(review, *, query=None, done=None):
    """
    The studies of the final selection, the ones to extract data from, by title: only those whose title has
    ``query``, and only the ones marked as done (``done=True``) or not (``False``) when asked; each with its quality
    score (``score``) and its extracted values prefetched (see ``filled``).
    """
    articles = (
        review.get_final_selection_articles()
        .prefetch_related("dataextraction_set__select_values")
        .order_by("title", "pk")
    )
    if query and query.strip():
        articles = articles.filter(title__icontains=query.strip())
    if done is not None:
        articles = articles.filter(finished_data_extraction=done)
    return articles


def filled(article):
    """How many fields have a value for ``article`` (of ``extraction_list``: its values come prefetched)."""
    return sum(1 for extraction in article.dataextraction_set.all() if has_value(extraction))


def without_evidence(article):
    """How many of those values have no evidence (``article`` of ``extraction_list``)."""
    return sum(
        1
        for extraction in article.dataextraction_set.all()
        if has_value(extraction) and not extraction.evidence.strip()
    )


def article_values(*, review, article_id):
    """One entry per field of the review, with the typed value (or None) for the article."""
    article = get_child(review.article_set, article_id, label="Article")
    extractions = {e.field_id: e for e in article.dataextraction_set.prefetch_related("select_values")}
    rows = []
    for field in review.dataextractionfield_set.all():
        extraction = extractions.get(field.pk)
        rows.append(
            {
                "field": field,
                "extraction": extraction,
                "value": serialize_value(field, extraction),
                "evidence": extraction.evidence if extraction else "",
                "needs_evidence": bool(extraction and has_value(extraction) and not extraction.evidence.strip()),
            }
        )
    return rows


def serialize_value(field, extraction):
    """JSON-friendly value of an extraction: str/number/bool/date string, lookup value(s) or None."""
    if extraction is None:
        return None
    if field.field_type == DataExtractionField.SELECT_ONE_FIELD:
        lookup = extraction._get_select_one_value()
        return lookup.value if lookup else None
    if field.field_type == DataExtractionField.SELECT_MANY_FIELD:
        return list(extraction.select_values.values_list("value", flat=True))
    if field.field_type == DataExtractionField.DATE_FIELD:
        return extraction.value or None
    value = extraction.get_value()
    return None if value == "" else value
