import os
from collections import Counter

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.http import FileResponse, Http404, HttpResponse, HttpResponseBadRequest, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse as r
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.http import require_POST

import xlwt

from parsifal.apps.accounts import services as integrations
from parsifal.apps.accounts.forms import model_label
from parsifal.apps.core import library_proxy
from parsifal.apps.core.exceptions import DomainError
from parsifal.apps.core.models import files_are_local, files_storage
from parsifal.apps.reviews.decorators import author_required
from parsifal.apps.reviews.models import (
    Article,
    DataExtractionField,
    Review,
    SearchSession,
    SelectionCriteria,
    SnowballCollection,
    Source,
    StudyDecision,
)
from parsifal.apps.reviews.services import (
    ai_runs,
    ai_screening as ai_screening_service,
    analytics,
    codes,
    decisions,
    extraction,
    full_texts,
    mapping,
    quality,
    reports,
    screening_requests,
    search,
    snowballing as snowballing_service,
    studies,
    study_columns,
    study_filters,
)


@author_required
@login_required
def conducting(request, username, review_name):
    return redirect(r("search_studies", args=(username, review_name)))


@author_required
@login_required
def search_studies(request, username, review_name):
    """
    Search: the base search string and the string of each source, each to copy, with the links that open the source
    (also through the user's library proxy, Settings → Library access).
    """
    review = request.review
    sessions = review.get_latest_source_search_strings().select_related("source")
    add_sources = review.sources.exclude(id__in=sessions.values("source__id"))
    proxy = integrations.library_proxy_address(request.user)
    context = {
        "review": review,
        "add_sources": add_sources,
        "source_strings": [(session, session.source.access_url(proxy)) for session in sessions],
        "access_label": library_proxy.label(proxy) if proxy else "",
    }
    return render(request, "conducting/conducting_search_studies.html", context)


@author_required
@login_required
@require_POST
def save_source_string(request):
    try:
        review = request.review
        source = review.sources.get(pk=request.POST.get("source-id"))
        search_string = request.POST.get("search_string")
        try:
            search_session = review.get_latest_source_search_strings().get(source=source)
        except SearchSession.DoesNotExist:
            search_session = SearchSession(review=review, source=source)
        before = search_session.search_string
        search_session.search_string = search_string
        search_session.save()
        search.record_source_string(review, source, before, search_string)
        return HttpResponse()
    except Exception:
        return HttpResponseBadRequest()


@author_required
@login_required
@require_POST
def remove_source_string(request):
    review = request.review
    source = get_object_or_404(review.sources, pk=request.POST.get("source-id"))
    try:
        search_session = review.get_latest_source_search_strings().get(source=source)
        search_session.delete()
        search.record_source_string(review, source, search_session.search_string, "")
    except SearchSession.DoesNotExist:
        pass
    messages.success(request, "{0} search string removed successfully!".format(source.name))
    return redirect(r("search_studies", args=(review.author.username, review.name)))


@author_required
@login_required
@require_POST
def import_base_string(request):
    try:
        review = request.review
        source = review.sources.get(pk=request.POST.get("source-id"))
        base_search_string = review.get_generic_search_string().search_string
        try:
            search_session = review.get_latest_source_search_strings().get(source=source)
        except SearchSession.DoesNotExist:
            search_session = SearchSession(review=review, source=source)
        before = search_session.search_string
        search_session.search_string = base_search_string
        search_session.save()
        search.record_source_string(review, source, before, base_search_string)
        return HttpResponse(base_search_string)
    except Exception:
        return HttpResponseBadRequest()


@author_required
@login_required
def import_studies(request, username, review_name):
    """
    Import Studies: each source with its studies and its date of search, and the known studies that evaluate the
    search (the test set: whether each was imported, the recall), added, edited (``?edit-known=<id>``) and removed.
    """
    review = request.review
    context = {
        "review": review,
        "sources": search.list_source_imports(review),
        "known": mapping.test_set_report(review),
        "editing_known": request.GET.get("edit-known", ""),
    }
    return render(request, "conducting/conducting_import_studies.html", context)


@author_required
@login_required
def study_selection(request, username, review_name):
    review = Review.objects.get(name=review_name, author__username__iexact=username)
    try:
        active_tab = int(request.GET["source"])
    except Exception:
        active_tab = -1

    add_sources = review.sources.count()
    import_articles = review.get_source_articles().count()

    steps_messages = []
    if not add_sources:
        steps_messages.append(
            'Use the <a href="{0}#sources-section">planning tab</a> to add sources to your review.'.format(
                r("protocol", args=(username, review_name))
            )
        )
    if not import_articles:
        steps_messages.append(
            'Import the studies using the <a href="{0}">import studies tab</a>.'.format(
                r("import_studies", args=(username, review_name))
            )
        )

    finished_all_steps = len(steps_messages) == 0

    return render(
        request,
        "conducting/conducting_study_selection.html",
        {
            "review": review,
            "active_tab": active_tab,
            "steps_messages": steps_messages,
            "finished_all_steps": finished_all_steps,
            # The Columns window: every column, the user's first in their order.
            "column_choices": study_columns.choices(study_columns.for_user(request.user)),
            "column_default": study_columns.DEFAULT,
        },
    )


@author_required
@login_required
@require_POST
def save_study_columns(request):
    """Keep the columns of the study list the user chose (``columns``, in order); the page then reloads the list."""
    get_object_or_404(Review, pk=request.POST.get("review-id"))
    try:
        columns = study_columns.save(request.user, request.POST.getlist("columns"))
    except DomainError as error:
        return JsonResponse({"error": str(error)}, status=400)
    return JsonResponse({"columns": columns})


def quality_panels(review, studies):
    """
    The panels of Quality Assessment for ``studies`` (a page of ``quality.assessment_list``, with their assessments
    prefetched), for ``partial_conducting_quality_assessment_panels.html``: each study with how many questions it has
    answered and the answer chosen for each question. Empty without questions and answers.
    """
    questions = codes.quality_questions(review)
    answers = list(review.get_quality_assessment_answers())
    if not (questions and answers):
        return [], answers
    panels = []
    for study in studies:
        chosen = {qa.question_id: qa.answer_id for qa in study.qualityassessment_set.all()}
        panels.append(
            {
                "study": study,
                "progress": "{0} of {1} answered".format(study.answered, len(questions)),
                "questions": [{"question": question, "chosen": chosen.get(question.pk)} for question in questions],
            }
        )
    return panels, answers


def _quality_list(request, review):
    """
    The page of studies to assess asked for, for the list's template: those whose title has ``q``, in the state
    ``show`` (all, done, pending, above or below the cutoff), in ``order`` (title or year, a leading "-" reverses it;
    kept in the session), ``page`` and ``per-page``.
    """
    order = request.GET.get("order") or request.session.get("quality_assessment_order") or "title"
    if order not in ("title", "-title", "year", "-year"):
        order = "title"
    if request.session.get("quality_assessment_order") != order:
        request.session["quality_assessment_order"] = order
    show = request.GET.get("show") if request.GET.get("show") in quality.STATES else "all"
    query = request.GET.get("q", "").strip()
    studies = quality.assessment_list(
        review, query=query, state=None if show == "all" else show, order=order
    ).prefetch_related("qualityassessment_set")
    context = _paginate(request, studies, "quality_per_page")
    context.update(
        order=order,
        show=show,
        query=query,
        filtered=bool(query) or show != "all",
    )
    context["quality_panels"], context["quality_answers"] = quality_panels(review, context["page"])
    return context


SNOWBALLING_TOOLS = ("Scopus", "Web of Science", "Google Scholar", "IEEE Xplore", "ACM Digital Library")


@author_required
@login_required
def snowballing(request, username, review_name):
    """
    Snowballing: by iteration, the seeds (the studies included in the iteration before; the search's for the first),
    each with its collections in both directions and the import of a new one, and what the iteration found.
    """
    review = request.review
    if not review.snowballing:
        messages.info(request, "Snowballing is not in the protocol: turn it on in its section, Snowballing.")
        return redirect(r("protocol", args=(review.author.username, review.name)) + "#snowballing-section")
    overview = snowballing_service.overview(review)
    context = {
        "review": review,
        "snowballing": overview,
        "source": review.sources.filter(pk=overview["source_id"]).first() if overview["source_id"] else None,
        "directions": [(key, label) for key, label in SnowballCollection.DIRECTIONS if key in overview["directions"]],
        "tools": SNOWBALLING_TOOLS,
        "today": timezone.localdate(),
    }
    return render(request, "conducting/conducting_snowballing.html", context)


def _snowballing_page(review, seed_id=None):
    url = r("snowballing", args=(review.author.username, review.name))
    return redirect(f"{url}#seed-{seed_id}" if seed_id else url)


@author_required
@login_required
@require_POST
def import_snowball_collection(request):
    """A collection (Snowballing): the .bib of a seed's references or citations, or none when the tool listed none."""
    review = request.review
    seed_id = request.POST.get("seed-id")
    upload = request.FILES.get("bibtex")
    none_found = request.POST.get("none-found") == "on"
    if upload is None and not none_found:
        messages.error(request, "Choose the .bib file, or tick that the tool listed none.")
        return _snowballing_page(review, seed_id)
    try:
        collection, result = snowballing_service.import_collection(
            review=review,
            seed_id=seed_id,
            direction=request.POST.get("direction"),
            tool=request.POST.get("tool", ""),
            content=None if none_found else upload.read(),
            collected_at=request.POST.get("collected-at", ""),
            actor=request.user,
        )
    except DomainError as error:
        messages.error(request, str(error))
        return _snowballing_page(review, seed_id)
    entries = collection.entries
    if entries:
        text = (
            f"{entries} {'entry' if entries == 1 else 'entries'} from {collection.tool}: {result.imported} new "
            f"{'study' if result.imported == 1 else 'studies'} to screen, {collection.already_in_review} already in "
            "the review."
        )
    else:
        text = f"Recorded that {collection.tool} listed none."
    messages.success(request, text)
    if result.failed:
        messages.warning(request, f"{result.failed} could not be read: " + " ".join(result.warnings[:5]))
    return _snowballing_page(review, seed_id)


@author_required
@login_required
@require_POST
def delete_snowball_collection(request):
    """Delete a collection and the studies it brought in, while none of them has been screened."""
    review = request.review
    seed_id = request.POST.get("seed-id")
    try:
        snowballing_service.delete_collection(
            review=review, collection_id=request.POST.get("collection-id"), actor=request.user
        )
    except DomainError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, "Collection deleted, with the studies it brought in.")
    return _snowballing_page(review, seed_id)


@author_required
@login_required
def quality_assessment(request, username, review_name):
    review = Review.objects.get(name=review_name, author__username__iexact=username)

    add_sources = review.sources.count()
    import_articles = review.get_source_articles().count()
    select_articles = review.get_accepted_articles().count()
    create_questions = review.get_quality_assessment_questions().count()
    create_answers = review.get_quality_assessment_answers().count()

    steps_messages = []

    if not add_sources:
        steps_messages.append(
            'Use the <a href="/'
            + username
            + "/"
            + review_name
            + '/planning/protocol/#sources-section">planning tab</a> to add sources to your review.'
        )
    if not import_articles:
        steps_messages.append(
            'Import the studies using the <a href="/'
            + username
            + "/"
            + review_name
            + '/conducting/import/">import studies tab</a>.'
        )
    if not select_articles:
        steps_messages.append(
            'Classify the imported studies using the <a href="/'
            + username
            + "/"
            + review_name
            + '/conducting/studies/">study selection tab</a>.'
        )
    if not create_questions:
        steps_messages.append(
            'Create quality assessment questions using the <a href="/'
            + username
            + "/"
            + review_name
            + '/planning/quality/#questions">planning tab</a>.'
        )
    if not create_answers:
        steps_messages.append(
            'Create quality assessment answers using the <a href="/'
            + username
            + "/"
            + review_name
            + '/planning/quality/#answers">planning tab</a>.'
        )

    finished_all_steps = len(steps_messages) == 0

    context = {"review": review, "steps_messages": steps_messages, "finished_all_steps": finished_all_steps}
    if finished_all_steps:
        context.update(_quality_list(request, review))
    return render(request, "conducting/conducting_quality_assessment.html", context)


def _extraction_values(study, fields):
    """
    Each field of the form with what ``study`` has in it: ``value``, the text of its input (dates as MM/DD/YYYY;
    true/false as "True" or "False"), or ``chosen``, the ids of the options chosen; its ``evidence``, and whether it
    still needs one (``needs_evidence``: a value without evidence).
    """
    extractions = {extraction.field_id: extraction for extraction in study.dataextraction_set.all()}
    rows = []
    for field in fields:
        found, value, chosen = extractions.get(field.pk), "", set()
        evidence = found.evidence if found is not None else ""
        needs_evidence = found is not None and extraction.has_value(found) and not evidence.strip()
        if found is not None:
            found.field = field  # loaded already: reading the value needs no query
            if field.is_select_field():
                chosen = {lookup.pk for lookup in found.select_values.all()}
            elif field.field_type == DataExtractionField.DATE_FIELD:
                value = found.get_date_value_as_string()
            elif field.field_type == DataExtractionField.BOOLEAN_FIELD:
                value = found.value if found.value in ("True", "False") else ""
            else:
                value = found.value
        rows.append(
            {"field": field, "value": value, "chosen": chosen, "evidence": evidence, "needs_evidence": needs_evidence}
        )
    return rows


def extraction_progress(filled, fields, without_evidence):
    """What a study's heading says of its extraction: "3 of 5 fields · 1 without evidence"."""
    text = "{0} of {1} fields".format(filled, fields)
    if without_evidence:
        text += " · {0} without evidence".format(without_evidence)
    return text


def extraction_panels(review, studies):
    """
    The panels of Data Extraction for ``studies`` (a page of ``extraction.extraction_list``), for
    ``partial_conducting_data_extraction_panels.html``: each study with how many fields have a value and the value of
    each field. Empty without fields.
    """
    fields = list(review.get_data_extraction_fields().prefetch_related("dataextractionlookup_set"))
    if not fields:
        return []
    field_codes = {field.pk: field.code for field in codes.fields(review)}
    for field in fields:
        field.code = field_codes.get(field.pk, "")
    return [
        {
            "study": study,
            "progress": extraction_progress(extraction.filled(study), len(fields), extraction.without_evidence(study)),
            "fields": _extraction_values(study, fields),
        }
        for study in studies
    ]


@author_required
@login_required
def data_extraction(request, username, review_name):
    review = Review.objects.get(name=review_name, author__username__iexact=username)

    add_sources = review.sources.count()
    import_articles = review.get_source_articles().count()
    select_articles = review.get_accepted_articles().count()
    create_fields = review.get_data_extraction_fields().count()

    steps_messages = []

    if not add_sources:
        steps_messages.append(
            'Use the <a href="/'
            + username
            + "/"
            + review_name
            + '/planning/protocol/#sources-section">planning tab</a> to add sources to your review.'
        )
    if not import_articles:
        steps_messages.append(
            'Import the studies using the <a href="/'
            + username
            + "/"
            + review_name
            + '/conducting/import/">import studies tab</a>.'
        )
    if not select_articles:
        steps_messages.append(
            'Classify the imported studies using the <a href="/'
            + username
            + "/"
            + review_name
            + '/conducting/studies/">study selection tab</a>.'
        )
    if not create_fields:
        steps_messages.append(
            'Create data extraction fields using the <a href="/'
            + username
            + "/"
            + review_name
            + '/planning/extraction/">planning tab</a>.'
        )

    finished_all_steps = not steps_messages

    tab = request.GET.get("tab", "todo")
    if tab not in ["todo", "done", "all"]:
        tab = "todo"

    is_finished = None

    if tab == "todo":
        is_finished = False
    elif tab == "done":
        is_finished = True
    elif tab == "all":
        is_finished = None

    # The studies of the tab, a page at a time, those whose title has ``q``; ``part=list``: only them and the pager.
    query = request.GET.get("q", "").strip()
    context = {
        "review": review,
        "steps_messages": steps_messages,
        "finished_all_steps": finished_all_steps,
        "tab": tab,
        "query": query,
    }
    if finished_all_steps:
        studies_to_extract = extraction.extraction_list(review, query=query, done=is_finished)
        context.update(_paginate(request, studies_to_extract, "extraction_per_page"))
        context["extraction_panels"] = extraction_panels(review, context["page"])
        context["extraction_fields"] = codes.fields(review)
        context["has_quality_assessment"] = review.has_quality_assessment_checklist()
    if request.GET.get("part") == "list":
        return render(request, "conducting/partial_conducting_data_extraction_list.html", context)
    return render(request, "conducting/conducting_data_extraction.html", context)


def _import_articles(request, review, source, content):
    try:
        result = studies.import_bibtex(review=review, source_id=source.pk, content=content, actor=request.user)
    except DomainError as error:
        messages.error(request, _("An error occurred while trying to parse the bibtex file. Error detail: %s") % error)
        return
    if result.imported > 0:
        messages.success(request, "{0} articles successfully imported to {1}!".format(result.imported, source.name))
    if result.failed > 0:
        messages.warning(
            request,
            "{0} articles could not be imported because of invalid format or invalid utf-8 string.".format(
                result.failed
            ),
        )
    for warning in result.warnings:
        if "could not be read" in warning:
            messages.warning(request, warning)
    if result.imported == 0 and result.failed == 0:
        messages.warning(request, "The bibtex file had no valid entry!")


@author_required
@login_required
@require_POST
def import_bibtex(request):
    review = request.review
    source = get_object_or_404(review.sources, pk=request.POST.get("source-id"))

    bibtex_file = request.FILES["bibtex"]

    ext = os.path.splitext(bibtex_file.name)[1]
    valid_extensions = [".bib", ".bibtex"]

    if ext in valid_extensions or bibtex_file.content_type == "application/x-bibtex":
        _import_articles(request, review, source, bibtex_file.read())
    else:
        messages.error(request, _("Invalid file type. Only .bib or .bibtex files are accepted."))

    return redirect(r("import_studies", args=(review.author.username, review.name)))


@author_required
@login_required
@require_POST
def import_bibtex_raw_content(request):
    bibtex_file = request.POST.get("bibtex_file")

    review = request.review
    source = get_object_or_404(review.sources, pk=request.POST.get("source-id"))

    _import_articles(request, review, source, bibtex_file or "")

    return redirect(r("import_studies", args=(review.author.username, review.name)))


@author_required
@login_required
@require_POST
def save_searched_at(request):
    """The date of search of a source (Import Studies), saved as soon as it changes; empty clears it."""
    try:
        session = search.update_source_search(
            review=request.review,
            source_id=request.POST.get("source-id"),
            searched_at=request.POST.get("searched-at", ""),
        )
    except DomainError as error:
        return HttpResponseBadRequest(str(error))
    return HttpResponse(session.searched_at.isoformat() if session.searched_at else "")


@author_required
@login_required
@require_POST
def clear_source_articles(request):
    review = get_object_or_404(Review, pk=request.POST["review-id"])
    try:
        count = studies.clear_articles(review=review, source_id=request.POST.get("source-id"))
    except DomainError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, _("%(count)s studies deleted.") % {"count": count})
    return redirect(r("import_studies", args=(review.author.username, review.name)))


@author_required
@login_required
@require_POST
def known_studies(request):
    """A known study of the test set (Import Studies), added, edited or removed (``action``)."""
    review = request.review
    action = request.POST.get("action")
    fields = {field: request.POST.get(field, "") for field in ("title", "doi", "notes")}
    try:
        if action == "add":
            mapping.add_test_set_article(review=review, **fields)
            messages.success(request, "The known study was added.")
        elif action == "update":
            mapping.update_test_set_article(review=review, item_id=request.POST.get("known-id"), **fields)
            messages.success(request, "The known study was saved.")
        elif action == "remove":
            mapping.remove_test_set_article(review=review, item_id=request.POST.get("known-id"))
            messages.success(request, "The known study was removed.")
    except DomainError as error:
        messages.error(request, str(error))
    return redirect(r("import_studies", args=(review.author.username, review.name)) + "#known-studies")


# The page sizes of the lists of Conducting: the study list, quality assessment and data extraction.
PER_PAGE_CHOICES = (10, 25, 50, 100)
PER_PAGE = 25


def _paginate(request, queryset, session_key):
    """
    The page of ``queryset`` asked for (``page``; past the last, the last), of the size chosen (``per-page``, kept in
    the session under ``session_key`` for the next time), with what the pager shows.
    """
    try:
        per_page = int(request.GET.get("per-page") or request.session.get(session_key) or PER_PAGE)
    except (TypeError, ValueError):
        per_page = PER_PAGE
    if per_page not in PER_PAGE_CHOICES:
        per_page = PER_PAGE
    if request.session.get(session_key) != per_page:
        request.session[session_key] = per_page
    page = Paginator(queryset, per_page).get_page(request.GET.get("page"))
    return {
        "page": page,
        "page_range": page.paginator.get_elided_page_range(page.number, on_each_side=2, on_ends=1),
        "per_page_choices": PER_PAGE_CHOICES,
    }


# The order of the study list by each column (services.studies.ORDERS), where its name differs from the column's.
COLUMN_ORDERS = {"ai_relevance": "ai_score"}


def _study_list_filters(review, params):
    """
    The study list's source tab (an unsaved Source: every source), its filters (``study_filters``: status, criteria,
    full text…), search and star.
    """
    source_id = params.get("source-id")
    source = Source() if source_id in (None, "", "None") else get_object_or_404(review.sources, pk=source_id)
    return source, study_filters.parse(params), params.get("q", "").strip(), params.get("starred") == "1"


def _round(review, params):
    """
    The screening round of the study list (rapid reviews): (``round``, ``round-state``: pending or decided by the
    user), or (None, None) — every study, as in other reviews.
    """
    stage = params.get("round") or None
    if not review.is_rapid_review or stage is None:
        return None, None
    return stage, params.get("round-state") or None


@author_required
@login_required
def source_articles(request):
    """
    The study list of a source's tab (``source-id``; ``None``: every source), a page at a time: the studies that
    pass its filters (``study_filters``: ``status`` U, A, R or D — several, ``U,R`` —, ``criteria``, ``full_text``…),
    match ``q`` (title, DOI, BibTeX key, authors, keywords or abstract), only the starred ones (``starred=1``), in
    ``order`` (a column; a leading "-" reverses it). ``part=list`` sends only the table and its pager: another page,
    filter or order.
    """
    review = get_object_or_404(Review, pk=request.GET.get("review-id"))
    try:
        source, filters, query, starred = _study_list_filters(review, request.GET)
    except DomainError as error:
        return HttpResponseBadRequest(str(error))
    stage, stage_state = _round(review, request.GET)
    order = request.GET.get("order") or "title"
    try:
        articles = studies.list_articles(
            review,
            source_id=source.pk,
            filters=filters,
            query=query,
            starred=True if starred else None,
            order=order,
            stage=stage,
            stage_state=stage_state,
            user=request.user,
        ).select_related("created_by__profile", "updated_by__profile", "starred_by__profile")
    except DomainError as error:
        return HttpResponseBadRequest(str(error))
    columns = study_columns.for_user(request.user)
    if stage == StudyDecision.TITLE:
        columns = [column for column in columns if column != "abstract"]  # the title round reads the titles only
    headings = []
    for heading in study_columns.headings(columns):
        key = COLUMN_ORDERS.get(heading["key"], heading["key"])
        sort = "asc" if order == key else "desc" if order == f"-{key}" else ""
        headings.append(dict(heading, order=key, sort=sort))
    context = {
        "review": review,
        "source": source,
        "columns": columns,
        "headings": headings,
        "order": order,
        "filtered": bool(filters) or bool(query) or starred or bool(stage),
        "round": stage,
        "criteria_codes": _criteria_codes(review),
        **_paginate(request, articles, "studies_per_page"),
    }
    if request.GET.get("part") == "list":
        return render(request, "conducting/partial_conducting_articles_list.html", context)
    in_source = review.article_set.filter(source_id=source.pk) if source.pk else review.article_set
    context["starred_count"] = in_source.filter(starred_at__isnull=False).count()
    context["starred"] = starred
    context["query"] = query
    context["filters"] = filters
    context["filter_chips"] = study_filters.chips(filters, study_filters.options(review))
    return render(request, "conducting/partial_conducting_articles.html", context)


@author_required
@login_required
def article_details(request):
    review_id = request.GET["review-id"]
    article_id = request.GET["article-id"]

    review = get_object_or_404(Review, pk=review_id)
    article = get_object_or_404(
        Article.objects.select_related("pdf__uploaded_by", "starred_by__profile", "snowball_collection__seed"),
        pk=article_id,
        review_id=review_id,
    )

    context = {"review": review, "article": article, "pdf_max_mb": full_texts.max_size_mb()}
    # The round the study list is at (rapid reviews): at the title round, the abstract is a click away.
    context["round"] = _round(review, request.GET)[0]
    # Via CAPES: the study through the user's library proxy (Settings → Library access).
    proxy = integrations.library_proxy_address(request.user)
    context.update(access_url=article.access_url(proxy), access_label=library_proxy.label(proxy) if proxy else "")
    context.update(_decisions_context(request, review, article))
    return render(request, "conducting/partial_conducting_article_details.html", context)


@author_required
@login_required
def study_window(request):
    """
    The study window of Quality Assessment and Data Extraction: the study to read (``article-id``), not to screen —
    its details, abstract and comments, its full text, and the links to it (through the user's library proxy too).
    """
    review = get_object_or_404(Review, pk=request.GET.get("review-id"))
    article = get_object_or_404(
        Article.objects.select_related(
            "pdf__uploaded_by__profile", "source", "selection_criteria", "snowball_collection__seed"
        ),
        pk=request.GET.get("article-id"),
        review=review,
    )
    proxy = integrations.library_proxy_address(request.user)
    context = {
        "review": review,
        "article": article,
        "pdf_max_mb": full_texts.max_size_mb(),
        "access_url": article.access_url(proxy),
        "access_label": library_proxy.label(proxy) if proxy else "",
        "criteria_codes": _criteria_codes(review),
    }
    return render(request, "conducting/partial_conducting_study.html", context)


def _article_pdf_tab(request, review, article_id, message=None):
    article = get_object_or_404(Article.objects.select_related("pdf__uploaded_by"), pk=article_id, review=review)
    context = {"review": review, "article": article, "pdf_max_mb": full_texts.max_size_mb(), "pdf_message": message}
    return render(request, "conducting/partial_conducting_article_pdf.html", context)


@login_required
@xframe_options_sameorigin
def article_pdf(request, article_id):
    """
    The study's PDF for the browser to show (the Full text tab frames it). Kept on this server, it is sent from
    here; kept in a bucket, the browser is sent to a link of the bucket that expires.
    """
    article = get_object_or_404(Article.objects.select_related("review", "pdf"), pk=article_id)
    if not article.review.is_author_or_coauthor(request.user) or article.pdf is None:
        raise Http404
    if files_are_local():
        return FileResponse(article.pdf.open(), content_type=article.pdf.content_type, filename=article.pdf.filename)
    return redirect(files_storage().url(article.pdf.key))


@author_required
@login_required
@require_POST
def star_article(request):
    """Star (``starred=1``) or unstar (``starred=0``) a study in the review; returns its star."""
    review = get_object_or_404(Review, pk=request.POST.get("review-id"))
    try:
        article = studies.set_starred(
            review=review,
            article_id=request.POST.get("article-id"),
            starred=request.POST.get("starred") == "1",
            actor=request.user,
        )
    except DomainError as error:
        return HttpResponseBadRequest(str(error))
    return render(request, "conducting/partial_conducting_article_star.html", {"article": article})


@author_required
@login_required
@require_POST
def upload_article_pdf(request):
    """Attach (or replace) the study's PDF; returns the Full text tab."""
    review = get_object_or_404(Review, pk=request.POST.get("review-id"))
    try:
        upload = request.FILES.get("pdf")
        if upload is None:
            raise DomainError("Choose a PDF to upload.")
        full_texts.attach_pdf(
            review=review, article_id=request.POST.get("article-id"), file=upload, actor=request.user
        )
    except DomainError as error:
        return HttpResponseBadRequest(str(error))
    return _article_pdf_tab(request, review, request.POST.get("article-id"), message="The PDF was uploaded.")


@author_required
@login_required
@require_POST
def remove_article_pdf(request):
    """Delete the study's PDF; returns the Full text tab."""
    review = get_object_or_404(Review, pk=request.POST.get("review-id"))
    try:
        full_texts.remove_pdf(review=review, article_id=request.POST.get("article-id"))
    except DomainError as error:
        return HttpResponseBadRequest(str(error))
    return _article_pdf_tab(request, review, request.POST.get("article-id"), message="The PDF was removed.")


def _decisions_context(request, review, article, message=None):
    rows = list(decisions.article_decisions(review=review, article_id=article.pk))
    mine = next((d for d in rows if d.user_id == request.user.pk), None)
    criteria = codes.criteria(review)
    return {
        "decisions": rows,
        "my_decision": mine,
        "inclusion_criteria": [item for item in criteria if item.criteria_type == SelectionCriteria.INCLUSION],
        "exclusion_criteria": [item for item in criteria if item.criteria_type == SelectionCriteria.EXCLUSION],
        "criteria_codes": {item.pk: item.code for item in criteria},
        "decision_stages": review.stage_choices(),
        "decision_statuses": Article.ARTICLE_STATUS,
        "decision_message": message,
    }


@author_required
@login_required
@require_POST
def record_decision(request):
    """Record the current user's independent decision for an article; returns the Reviewers tab partial."""
    review = get_object_or_404(Review, pk=request.POST.get("review-id"))
    try:
        decision = decisions.record_decision(
            review=review,
            article_id=request.POST.get("article-id"),
            actor=request.user,
            status=request.POST.get("decision-status"),
            stage=request.POST.get("decision-stage") or None,
            criteria_id=request.POST.get("decision-criteria") or None,
            comments=request.POST.get("decision-comments", ""),
        )
    except DomainError as error:
        return HttpResponseBadRequest(str(error))
    context = {"review": review, "article": decision.article}
    context.update(_decisions_context(request, review, decision.article, message="Your decision was recorded."))
    return render(request, "conducting/partial_conducting_article_decisions.html", context)


RULE_LABELS = (
    (decisions.RULE_UNANIMOUS, "Unanimous — all reviewers agree"),
    (decisions.RULE_ANY_INCLUDE, "Any include — accepted if any reviewer accepts"),
    (decisions.RULE_MAJORITY, "Majority — strict majority of reviewers"),
)


def _agreement_context(request, review, stage, result=None, user_a_id=None, user_b_id=None):
    """The agreement panel: the two reviewers compared (``user_a_id``, ``user_b_id``; the first two by default)."""
    context = {
        "review": review,
        "stage": stage,
        "stage_label": dict(StudyDecision.STAGES).get(stage, stage),
        "stages": review.stage_choices(),
        "rules": RULE_LABELS,
        "rule_label": dict(RULE_LABELS).get(result["rule"], result["rule"]).split(" — ")[0] if result else None,
        "summary": decisions.summary(review),
        "result": result,
        "selected_rule": result["rule"] if result else None,
        "agreement": None,
        "agreement_error": None,
        "reviewers": list(decisions.reviewers(review, stage=stage)),
        "user_a": None,
        "user_b": None,
    }
    try:
        user_a, user_b = decisions.pair(review, stage, user_a_id, user_b_id)
        context.update(user_a=user_a, user_b=user_b)
        context["agreement"] = decisions.agreement(
            review=review, stage=stage, user_a_id=user_a.pk, user_b_id=user_b.pk
        )
        context["disagreements"] = decisions.disagreements(
            review=review, stage=stage, user_a_id=user_a.pk, user_b_id=user_b.pk
        )
    except DomainError as error:
        context.setdefault("disagreements", [])
        context["agreement_error"] = str(error)
    # Who set the status the disagreeing articles have now: a person who consolidated, or the run of an AI reviewer.
    context["status_set_by"] = Counter(
        row["article"].updated_by.username if row["article"].updated_by else "nobody"
        for row in context["disagreements"]
    ).most_common()
    return context


@author_required
@login_required
def agreement(request):
    """
    Reviewer agreement panel: summary, Cohen's kappa and disagreements between the two reviewers chosen (``user-a``,
    ``user-b``; the first two by default), and the consolidation form.
    """
    review = get_object_or_404(Review, pk=request.GET.get("review-id"))
    stage = request.GET.get("stage") or review.first_stage
    if stage not in review.stages():
        return HttpResponseBadRequest("Unknown stage.")
    context = _agreement_context(request, review, stage, None, request.GET.get("user-a"), request.GET.get("user-b"))
    return render(request, "conducting/partial_conducting_agreement.html", context)


@author_required
@login_required
@require_POST
def consolidate(request):
    """
    Set Article.status from the decisions of the two reviewers compared (``user-a``, ``user-b``) with the chosen rule;
    re-renders the agreement panel.
    """
    review = get_object_or_404(Review, pk=request.POST.get("review-id"))
    stage = request.POST.get("stage") or review.first_stage
    user_a_id, user_b_id = request.POST.get("user-a"), request.POST.get("user-b")
    try:
        user_ids = [user.pk for user in decisions.pair(review, stage, user_a_id, user_b_id)]
        result = decisions.consolidate(
            review=review,
            stage=stage,
            rule=request.POST.get("rule", decisions.RULE_UNANIMOUS),
            actor=request.user,
            user_ids=user_ids,
        )
    except DomainError as error:
        return HttpResponseBadRequest(str(error))
    context = _agreement_context(request, review, stage, result, *user_ids)
    return render(request, "conducting/partial_conducting_agreement.html", context)


@author_required
@login_required
def ai_screening(request):
    """
    The setup window of Exclude, Include or Screen with AI (``phase``): every setting of the review's last run of
    that action, Parsifal's defaults with ``defaults`` (Restore defaults), or the settings of the run ``run-id`` to
    run it again.
    """
    review = get_object_or_404(Review, pk=request.GET.get("review-id"))
    restored = bool(request.GET.get("defaults"))
    try:
        like = ai_screening_service.get_run(review, request.GET["run-id"]) if request.GET.get("run-id") else None
        if like is not None:
            settings = {**ai_runs.rerun_settings(review, like), "run": like}
        else:
            phase = ai_screening_service.clean_phase(request.GET.get("phase"))
            settings = ai_screening_service.starting_settings(review, phase, defaults=restored)
        if request.GET.get("stage"):
            # Another round chosen in the window (rapid reviews): its own default request.
            stage = ai_screening_service.clean_stage(review, request.GET["stage"])
            if stage != settings["stage"]:
                settings.update(stage=stage, template=screening_requests.default(settings["phase"], stage))
    except DomainError as error:
        return HttpResponseBadRequest(str(error))
    phase = settings["phase"]
    integration = ai_screening_service.jev_integration(review)
    defaults = ai_screening_service.default_context(review)
    defaults.update({name: value for name, value in (settings["context"] or {}).items() if value is not None})
    agent_ids = ai_screening_service.agent_ids(review)
    reviewers = [
        {"user": member, "is_agent": member.pk in agent_ids, "is_you": member.pk == request.user.pk}
        for member in ai_screening_service.reviewer_choices(review)
    ]
    selected = settings["reviewer_id"]
    if selected not in {row["user"].pk for row in reviewers}:
        selected = reviewers[0]["user"].pk if len(reviewers) == 1 else None
    selected_model = settings["model"] or (integration.model if integration else "")
    models, models_error = integrations.jev_models(review.author) if integration else ([], "")
    if integration and selected_model not in {model["name"] for model in models}:
        models = [*models, {"name": selected_model, "description": "", "release_date": ""}] if models else []
    unfinished = ai_screening_service.unfinished_run(review)
    # Every criterion of the action, checked when the run sends it; an inclusion criterion with its threshold.
    chosen = set(settings["criteria_ids"])
    thresholds = settings["thresholds"] or {}
    options = [
        dict(
            option,
            checked=option["id"] in chosen,
            threshold=thresholds.get(option["key"], ai_screening_service.DEFAULT_THRESHOLD),
        )
        for option in ai_screening_service.criteria_options(review, phase)
    ]
    threshold, min_threshold, max_threshold, min_inclusion_threshold = ai_screening_service.threshold_range()
    if settings["threshold"] is not None:
        threshold = settings["threshold"]
    statuses = settings["statuses"] or ai_screening_service.DEFAULT_STATUSES[phase]
    context = {
        "review": review,
        "phase": phase,
        "like": like,
        "from_run": None if like else settings["run"],
        "restored": restored,
        "selected_model": selected_model,
        "selected_source": settings["source_id"] or "",
        "guidance": settings["guidance"],
        "exclusion": phase in (ai_screening_service.EXCLUSION, ai_screening_service.SCREEN),
        "inclusion": phase in (ai_screening_service.INCLUSION, ai_screening_service.SCREEN),
        "screen": phase == ai_screening_service.SCREEN,
        "label": ai_screening_service.LABELS[phase],
        "inclusion_rule": review.get_inclusion_rule_display(),
        "integration": integration,
        "key_owner": review.author,
        "is_key_owner": request.user.pk == review.author_id,
        "unfinished": unfinished,
        "unfinished_label": ai_screening_service.LABELS[unfinished.phase] if unfinished else "",
        "unfinished_active": unfinished is not None and ai_screening_service.is_active(unfinished),
        "unfinished_progress": ai_screening_service.progress(unfinished) if unfinished else None,
        "reviewers": reviewers,
        "selected_reviewer": selected,
        "models": [{"name": m["name"], "label": model_label(m)} for m in models],
        "models_error": models_error,
        "inclusion_options": [option for option in options if option["key"].startswith("I")],
        "exclusion_options": [option for option in options if option["key"].startswith("E")],
        "context_fields": [
            {"name": name, "label": label, "value": defaults[name], "limit": limit, "multiline": limit > 255}
            for name, label, limit in ai_screening_service.CONTEXT_FIELDS
        ],
        "guidance_length": ai_screening_service.GUIDANCE_LENGTH,
        "threshold": threshold,
        "min_threshold": min_threshold,
        "max_threshold": max_threshold,
        "min_inclusion_threshold": min_inclusion_threshold,
        "sources": [
            {"id": "", "name": "All sources"},
            *({"id": s.pk, "name": s.name} for s in review.sources.order_by("name")),
        ],
        "statuses": [
            {"code": code, "label": label, "checked": code in statuses}
            for code, label in ai_screening_service.STATUSES
        ],
        # Studies per source and status: the page adds up the checked statuses of the chosen source.
        "counts": ai_screening_service.scope_counts(review),
        "template": screening_requests.as_text(settings["template"]),
        "placeholders": screening_requests.PLACEHOLDERS,
        # Rapid reviews: the round the decisions are recorded at, and only the studies of it not screened yet.
        "stages": (
            [(stage, label) for stage, label in review.stage_choices() if stage in ai_screening_service.AI_STAGES]
            if review.is_rapid_review
            else []
        ),
        "selected_stage": settings["stage"],
        "pending": settings["pending"],
    }
    try:
        ai_screening_service.clean_criteria(review, phase)
    except DomainError as error:
        context["missing_criteria"] = str(error)
    return render(request, "conducting/partial_conducting_ai_screening.html", context)


def _ai_screening_error(error):
    return JsonResponse({"error": str(error)}, status=400)


def _ai_screening_settings(request):
    """The settings of the window's form shared by a run and its preview."""
    return {
        "phase": request.POST.get("phase"),
        "model": request.POST.get("model"),
        "context": {
            name: request.POST.get(f"context-{name}", "") for name, _, _ in ai_screening_service.CONTEXT_FIELDS
        },
        "guidance": request.POST.get("guidance", ""),
        "template": request.POST.get("template"),
        "source_id": request.POST.get("source-id", ""),  # "": all sources
        "statuses": request.POST.getlist("statuses"),
        # The window marks its criteria checkboxes, so that none checked is not mistaken for none sent.
        "criteria_ids": request.POST.getlist("criteria") if request.POST.get("criteria-sent") else None,
        "stage": request.POST.get("stage") or None,
    }


@author_required
@login_required
@require_POST
def ai_screening_start(request):
    review = get_object_or_404(Review, pk=request.POST.get("review-id"))
    try:
        run = ai_screening_service.start_run(
            review=review,
            actor=request.user,
            reviewer_id=request.POST.get("reviewer-id"),
            threshold=request.POST.get("threshold"),
            # Inclusion criteria: one threshold each, in fields named threshold-I1, threshold-I2…
            thresholds={
                name.removeprefix("threshold-"): value
                for name, value in request.POST.items()
                if name.startswith("threshold-")
            },
            pending=request.POST.get("pending") == "on",
            **_ai_screening_settings(request),
        )
    except DomainError as error:
        return _ai_screening_error(error)
    return JsonResponse({"run": ai_screening_service.progress(run)})


@author_required
@login_required
@require_POST
def ai_screening_preview(request):
    """What a run with the window's settings would send to Jev about the first study in scope (nothing is sent)."""
    review = get_object_or_404(Review, pk=request.POST.get("review-id"))
    try:
        preview = ai_screening_service.preview(
            review=review,
            article_id=request.POST.get("article-id") or None,
            **_ai_screening_settings(request),
        )
    except DomainError as error:
        return _ai_screening_error(error)
    article = preview["article"]
    return JsonResponse(
        {"article": {"id": article.pk, "title": article.title or article.bibtex_key}, "request": preview["request"]}
    )


@author_required
@login_required
@require_POST
def ai_screening_step(request):
    """Screen the next few studies of the run; the page calls this until the run is no longer running."""
    review = get_object_or_404(Review, pk=request.POST.get("review-id"))
    try:
        run = ai_screening_service.get_run(review, request.POST.get("run-id"))
        results = ai_screening_service.process_step(run=run, actor=request.user)
    except DomainError as error:
        return _ai_screening_error(error)
    return JsonResponse(
        {
            "run": ai_screening_service.progress(run),
            "results": [
                {
                    "title": result.article.title or result.article.bibtex_key,
                    "outcome": result.outcome,
                    # The status names the study list has: the run's decision, and the one the study kept instead.
                    "status": ai_screening_service.STATUS_NAMES.get(ai_screening_service.result_status(result)),
                    "kept": ai_screening_service.STATUS_NAMES.get(ai_screening_service.kept_status(result)),
                    "p_exclude": result.p_exclude,
                    "p_include": result.p_include,
                    "criteria": ai_screening_service.criteria_key(run, result.selection_criteria_id),
                    "error": result.error,
                }
                for result in results
            ],
        }
    )


@author_required
@login_required
@require_POST
def ai_screening_impact(request):
    """What a run with the window's settings would rewrite, to confirm before starting it (nothing is started)."""
    review = get_object_or_404(Review, pk=request.POST.get("review-id"))
    try:
        impact = ai_runs.impact(
            review=review,
            reviewer_id=request.POST.get("reviewer-id"),
            phase=request.POST.get("phase"),
            statuses=request.POST.getlist("statuses"),
            source_id=request.POST.get("source-id", ""),
            stage=request.POST.get("stage") or None,
            pending=request.POST.get("pending") == "on",
        )
    except DomainError as error:
        return _ai_screening_error(error)
    return JsonResponse(impact)


def _clock(seconds):
    """Seconds as m:ss, or h:mm:ss from an hour on (as the run's window shows its time)."""
    seconds = max(0, round(seconds))
    hours, rest = divmod(seconds, 3600)
    minutes, seconds = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"


def _run_settings(run, sources):
    """Threshold(s), statuses and source of a run, as the AI runs window lists them."""
    parameters = run.parameters
    if parameters.get("thresholds"):
        thresholds = " · ".join(f"{key} {value:.2f}" for key, value in parameters["thresholds"].items())
    elif parameters.get("threshold") is not None:
        thresholds = f"{parameters['threshold']:.2f}"
    else:
        thresholds = "—"
    names = dict(ai_screening_service.STATUSES)
    statuses = ", ".join(names.get(code, code) for code in parameters.get("statuses", []))
    source = sources.get(parameters.get("source_id"), "All sources") if parameters.get("source_id") else "All sources"
    return {"thresholds": thresholds, "statuses": statuses or "—", "source": source}


def _run_state(run):
    if run.status == run.RUNNING:
        return "Screening now" if ai_screening_service.is_active(run) else "Interrupted"
    return run.get_status_display()


def _run_rows(review, runs):
    """The AI runs window's rows for ``runs``: what each is, how it went and whether it can be undone."""
    controls = ai_runs.controls(review, runs)
    sources = dict(review.sources.values_list("pk", "name"))
    rows = []
    for run in runs:
        progress = ai_screening_service.progress(run)
        finished = run.status == run.FINISHED and run.finished_at
        rows.append(
            {
                "run": run,
                "label": ai_screening_service.LABELS[run.phase],
                "progress": progress,
                "decided": progress["processed"] - progress["failed"],  # the studies that got a decision
                "state": _run_state(run),
                # A discarded run ended when the next one started: only a finished run's time says how long it took.
                "duration": _clock((run.finished_at - run.created_at).total_seconds()) if finished else "",
                **_run_settings(run, sources),
                **controls[run.pk],
            }
        )
    return rows


def _ai_runs_context(review, message=None):
    rows = _run_rows(review, list(ai_screening_service.list_runs(review)))
    latest = next((row["run"] for row in rows if row["latest"]), None)
    return {"review": review, "rows": rows, "latest": latest, "message": message}


@author_required
@login_required
def ai_runs_window(request):
    """The AI runs window: every Exclude, Include and Retain with AI run, how much of it stands, run again, undo."""
    review = get_object_or_404(Review, pk=request.GET.get("review-id"))
    return render(request, "conducting/partial_conducting_ai_runs.html", _ai_runs_context(review))


@author_required
@login_required
def ai_run(request):
    """One run in the AI runs window: its settings and what Jev answered for each study."""
    review = get_object_or_404(Review, pk=request.GET.get("review-id"))
    try:
        run = ai_screening_service.get_run(review, request.GET.get("run-id"))
    except DomainError as error:
        return HttpResponseBadRequest(str(error))
    standing = set(run.decisions.values_list("article_id", flat=True))
    statuses = dict(Article.ARTICLE_STATUS)
    results = []
    for result in ai_screening_service.list_results(run):
        if run.phase in (ai_screening_service.EXCLUSION, ai_screening_service.SCREEN):
            probability = result.p_exclude
        else:
            probability = result.p_include
        details = []
        if result.outcome == "excluded" and run.phase != ai_screening_service.RETENTION:
            details.append(ai_screening_service.criteria_key(run, result.selection_criteria_id) or "")
        if run.phase in (ai_screening_service.INCLUSION, ai_screening_service.SCREEN) and result.probabilities:
            details += [f"{key} {value:.2f}" for key, value in result.probabilities.items() if key.startswith("I")]
        detail = " · ".join(part for part in details if part)
        results.append(
            {
                "result": result,
                "title": result.article.title or result.article.bibtex_key,
                "previous": statuses.get(result.previous_status, ""),
                # The study's status as the run left it (a status the study list has), or why it was not screened.
                "outcome": statuses.get(ai_screening_service.result_status(result)) or result.get_outcome_display(),
                "kept": statuses.get(ai_screening_service.kept_status(result)),
                "probability": probability,
                "detail": detail,
                "standing": result.article_id in standing,
            }
        )
    context = {
        "review": review,
        "row": _run_rows(review, [run])[0],
        "parameters": run.parameters,
        "template": screening_requests.as_text(run.parameters["template"]) if run.parameters.get("template") else "",
        "context_fields": [
            (label, run.parameters.get("context", {}).get(name, ""))
            for name, label, _limit in ai_screening_service.CONTEXT_FIELDS
        ],
        "results": results,
        "outcomes": sorted({row["outcome"] for row in results}),
    }
    return render(request, "conducting/partial_conducting_ai_run.html", context)


@author_required
@login_required
def ai_run_undo(request):
    """
    Undo a run: GET shows what undoing it would do, POST does it and returns the list of runs with what was done.
    """
    data = request.POST if request.method == "POST" else request.GET
    review = get_object_or_404(Review, pk=data.get("review-id"))
    try:
        if request.method != "POST":
            summary = ai_runs.undo_preview(review=review, run_id=data.get("run-id"))
            run = ai_screening_service.get_run(review, summary["run_id"])
            context = {
                "review": review,
                "run": run,
                "label": ai_screening_service.LABELS[run.phase],
                "summary": summary,
                # The run that becomes the latest once this one is undone.
                "previous": review.screening_runs.exclude(pk=run.pk).order_by("-created_at", "-pk").first(),
                "back_to": [
                    (label, summary["back_to"][code])
                    for code, label in Article.ARTICLE_STATUS
                    if code in summary["back_to"]
                ],
            }
            return render(request, "conducting/partial_conducting_ai_run_undo.html", context)
        summary = ai_runs.undo_run(review=review, actor=request.user, run_id=data.get("run-id"))
    except DomainError as error:
        return HttpResponseBadRequest(str(error))
    context = _ai_runs_context(review, message=summary["message"])
    return render(request, "conducting/partial_conducting_ai_runs.html", context)


"""
@author_required
@login_required
def articles_upload(request):
    if request.method == 'POST':
        form = ArticleUploadForm(request.POST, request.FILES)
        if form.is_valid():
            uploaded_file = request.FILES['article_file']
            review_id = request.POST.get('review-id')
            review = Review.objects.get(pk=review_id)

            article_id = request.POST.get('article-id')
            article = Article.objects.get(pk=article_id)

            article_file = ArticleFile(review=review,
                    article=article,
                    user=request.user,
                    article_file=uploaded_file,
                    name=uploaded_file.name,
                    size=uploaded_file.size)
            article_file.save()

            results = [ { 'name': article_file.name, 'size': article_file.size } ]

            return HttpResponse(json.dumps(results), content_type='application/json')
        else:
            return HttpResponseBadRequest()
    else:
        return HttpResponseBadRequest()
"""


def _criteria_codes(review):
    return {criteria.pk: criteria.code for criteria in codes.criteria(review)}


def build_article_table_row(article, columns=study_columns.DEFAULT):
    """The study's row in the study list, as the list renders it (after a save, it replaces the old one)."""
    context = {"article": article, "columns": columns, "criteria_codes": _criteria_codes(article.review)}
    return render_to_string("conducting/partial_conducting_article_row.html", context)


@author_required
@login_required
def save_article_details(request):
    if request.method == "POST":
        try:
            article_id = request.POST["article-id"]
            review = request.review

            if article_id != "None":
                article = get_object_or_404(review.article_set, pk=article_id)
                tracker = studies.track_study(article)
            else:
                source = get_object_or_404(review.sources, pk=request.POST["source-id"])
                article, tracker = Article(review=review, source=source), None
            old_status = article.status

            article.bibtex_key = request.POST["bibtex-key"][:100]
            article.title = request.POST["title"][:1000]
            article.author = request.POST["author"][:1000]
            article.journal = request.POST["journal"][:1000]
            article.year = request.POST["year"][:10]
            article.pages = request.POST["pages"][:20]
            article.volume = request.POST["volume"][:100]
            article.author = request.POST["author"][:1000]
            article.abstract = request.POST["abstract"][:4000]
            article.document_type = request.POST["document-type"][:100]
            article.doi = request.POST["doi"][:50]
            article.url = request.POST["url"][:500]
            article.affiliation = request.POST["affiliation"][:500]
            article.author_keywords = request.POST["author_keywords"][:500]
            article.keywords = request.POST["keywords"][:500]
            article.publisher = request.POST["publisher"][:100]
            article.issn = request.POST["issn"][:50]
            article.language = request.POST["language"][:50]
            article.note = request.POST["note"][:500]

            article.comments = request.POST["comments"][:4000]
            status = request.POST["status"][:1]
            if status in (Article.UNCLASSIFIED, Article.REJECTED, Article.ACCEPTED, Article.DUPLICATED):
                article.status = status

            selection_criteria_id = request.POST.get("selection_criteria")
            try:
                selection_criteria = review.selectioncriteria_set.get(pk=selection_criteria_id)
                article.selection_criteria = selection_criteria
            except Exception:
                article.selection_criteria = None

            stage = _round(review, request.POST)[0] if tracker is not None else None
            if stage:
                decisions.check_round(review, stage)
            article.updated_by = request.user
            article.save()
            if tracker is None:
                studies.record_study_added(review, article)
            else:
                if stage and article.status != old_status:
                    # Round mode: the status given is also the reviewer's decision at the round.
                    decisions.record_round(
                        review=review,
                        article_ids=[article.pk],
                        actor=request.user,
                        status=article.status,
                        stage=stage,
                        criteria_id=article.selection_criteria_id,
                    )
                studies.record_study_changes(review, article, tracker, stage=stage)

            return HttpResponse(build_article_table_row(article, study_columns.for_user(request.user)))
        except Exception:
            return HttpResponseBadRequest()
    else:
        return HttpResponseBadRequest()


@author_required
@login_required
def save_quality_assessment(request):
    """Answer a question for a study, or clear its answer (an empty ``answer-id``: the answer clicked again)."""
    try:
        review = get_object_or_404(Review, pk=request.POST["review-id"])
        article_id = request.POST["article-id"]
        quality.assess(
            review=review,
            article_id=article_id,
            question_id=request.POST["question-id"],
            answer_id=request.POST["answer-id"] or None,
            actor=request.user,
        )
        return HttpResponse(quality.article_score(review=review, article_id=article_id))
    except DomainError as error:
        return HttpResponseBadRequest(str(error))
    except KeyError:
        return HttpResponseBadRequest()


@author_required
@login_required
def quality_assessment_detailed(request):
    """The Detailed tab of Quality Assessment (see ``_quality_list``); ``part=list``: only the studies and pager."""
    review = get_object_or_404(Review, pk=request.GET.get("review-id"))
    context = {"review": review, **_quality_list(request, review)}
    if request.GET.get("part") == "list":
        return render(request, "conducting/partial_conducting_quality_assessment_list.html", context)
    return render(request, "conducting/partial_conducting_quality_assessment_detailed.html", context)


@author_required
@login_required
def quality_assessment_summary(request):
    """The Summary tab: each accepted study's score, by title (one query, ``quality.summary``)."""
    review = request.review
    return render(
        request,
        "conducting/partial_conducting_quality_assessment_summary.html",
        {"review": review, "summary": quality.summary(review)},
    )


def _multiple_articles_action(request, status=None):
    """
    The Action of the study list on the studies checked (``article_ids``, "1|2|3"), or with ``select-all=filter`` on
    every study of the list: its source tab, filters, search and star, every page.
    """
    try:
        review = request.review
        stage, stage_state = _round(review, request.POST)
        if request.POST.get("select-all") == "filter":
            source, filters, query, starred = _study_list_filters(review, request.POST)
            article_ids = studies.selected_ids(
                review,
                all_matching=True,
                source_id=source.pk,
                filters=filters,
                query=query,
                starred=True if starred else None,
                stage=stage,
                stage_state=stage_state,
                user=request.user,
            )
        else:
            article_ids = [pk for pk in request.POST["article_ids"].split("|") if pk]
        if article_ids:
            if status is None:
                studies.delete_articles(review=review, article_ids=article_ids)
            else:
                studies.set_status(
                    review=review, article_ids=article_ids, status=status, actor=request.user, stage=stage
                )
        return HttpResponse()
    except DomainError as error:
        return HttpResponseBadRequest(str(error))
    except KeyError:
        return HttpResponseBadRequest()


@author_required
@login_required
@require_POST
def multiple_articles_action_remove(request):
    return _multiple_articles_action(request)


@author_required
@login_required
@require_POST
def multiple_articles_action_unclassify(request):
    return _multiple_articles_action(request, Article.UNCLASSIFIED)


@author_required
@login_required
@require_POST
def multiple_articles_action_accept(request):
    return _multiple_articles_action(request, Article.ACCEPTED)


@author_required
@login_required
@require_POST
def multiple_articles_action_reject(request):
    return _multiple_articles_action(request, Article.REJECTED)


@author_required
@login_required
@require_POST
def multiple_articles_action_duplicated(request):
    return _multiple_articles_action(request, Article.DUPLICATED)


@author_required
@login_required
def save_data_extraction(request):
    try:
        review = get_object_or_404(Review, pk=request.POST["review-id"])
        article_id = request.POST["article-id"]
        field_id = request.POST["field-id"]
        value = request.POST["value"]
        field = get_object_or_404(DataExtractionField, pk=field_id, review=review)
        if field.field_type == DataExtractionField.SELECT_MANY_FIELD:
            # The legacy form posts one lookup id per click and expects it to be toggled.
            extraction.toggle_select_value(
                review=review, article_id=article_id, field_id=field_id, lookup_id=value, actor=request.user
            )
        else:
            extraction.set_value(
                review=review, article_id=article_id, field_id=field_id, value=value, actor=request.user
            )
        return HttpResponse()
    except DomainError as error:
        return HttpResponseBadRequest(str(error))
    except KeyError:
        return HttpResponseBadRequest()


@author_required
@login_required
@require_POST
def save_data_extraction_evidence(request):
    """The evidence of a value extracted (``evidence``: where the study supports it)."""
    try:
        review = get_object_or_404(Review, pk=request.POST["review-id"])
        extraction.set_evidence(
            review=review,
            article_id=request.POST["article-id"],
            field_id=request.POST["field-id"],
            evidence=request.POST["evidence"],
            actor=request.user,
        )
        return HttpResponse()
    except DomainError as error:
        return HttpResponseBadRequest(str(error))
    except KeyError:
        return HttpResponseBadRequest()


@author_required
@login_required
@require_POST
def clear_data_extraction(request):
    """
    Delete extracted data (Data Extraction's Delete data window): the values with their evidence, or only the
    evidence (``what=evidence``); of every study or one (``article-id``), of every field or the ones checked.
    """
    review = request.review
    page = r("data_extraction", args=(review.author.username, review.name))
    tab = request.POST.get("tab")
    if tab in ("todo", "done", "all"):
        page += f"?tab={tab}"
    chosen = request.POST.getlist("field-ids")
    if not chosen:
        messages.error(request, "Choose the fields whose data is deleted.")
        return redirect(page)
    every_field = set(chosen) >= {str(pk) for pk in review.dataextractionfield_set.values_list("pk", flat=True)}
    article_id = request.POST.get("article-id")
    try:
        result = extraction.clear_values(
            review=review,
            article_ids=[article_id] if article_id else None,
            all_studies=not article_id,
            field_ids=None if every_field else chosen,
            evidence_only=request.POST.get("what") == "evidence",
            actor=request.user,
        )
    except DomainError as error:
        messages.error(request, str(error))
        return redirect(page)
    (messages.success if result["studies"] else messages.info)(request, result["message"])
    return redirect(page)


@author_required
@login_required
def save_data_extraction_status(request):
    try:
        review = get_object_or_404(Review, pk=request.POST["review-id"])
        extraction.mark_done(
            review=review, article_id=request.POST.get("article-id"), done=request.POST.get("action") == "mark_as_done"
        )
        return HttpResponse()
    except DomainError as error:
        return HttpResponseBadRequest(str(error))
    except KeyError:
        return HttpResponseBadRequest()


@author_required
@login_required
def find_duplicates(request):
    review_id = request.GET["review-id"]
    review = Review.objects.get(pk=review_id)
    duplicates = studies.find_duplicates(review)
    return render(request, "conducting/partial_conducting_find_duplicates.html", {"duplicates": duplicates})


@author_required
@login_required
def resolve_duplicated(request):
    try:
        review = get_object_or_404(Review, pk=request.POST["review-id"])
        studies.resolve_duplicates(review=review, article_ids=[request.POST["article-id"]], actor=request.user)
        return HttpResponse()
    except DomainError as error:
        return HttpResponseBadRequest(str(error))
    except KeyError:
        return HttpResponseBadRequest()


@author_required
@login_required
def resolve_all(request):
    try:
        review = get_object_or_404(Review, pk=request.POST["review-id"])
        marked = studies.resolve_duplicates(review=review, actor=request.user)
        return HttpResponse(",".join(str(article.pk) for article in marked))
    except (DomainError, KeyError):
        return HttpResponseBadRequest()


@author_required
@login_required
def new_article(request):
    review = request.review
    source = get_object_or_404(review.sources, pk=request.GET.get("source-id"))
    article = Article(review=review, source=source)
    return render(request, "conducting/partial_conducting_article_details.html", {"article": article})


def _selection_funnel(summary, review):
    """
    The study selection as a funnel (Data Analysis, drawn as a bar chart like the others): each stage with its count
    and its share of the stage it comes from.
    """
    total, unique, accepted = summary["total"], summary["unique"], summary["accepted"]

    def stage(key, label, count, base, of):
        return {
            "key": key,
            "label": label,
            "count": count,
            "share": round(100 * count / base) if base else None,
            "of": of,
        }

    cutoff = review.has_quality_assessment_checklist() and review.quality_assessment_cutoff_score > 0.0
    return [
        stage("imported", "Imported", total, total, ""),
        stage("duplicated", "− Duplicated", summary["duplicated"], total, "of the imported"),
        stage("unique", "Not duplicated", unique, total, "of the imported"),
        stage("rejected", "− Rejected", summary["rejected"], unique, "of the not duplicated"),
        stage(
            "unclassified", "− Unclassified", summary["unclassified"], unique, "of the not duplicated, still to decide"
        ),
        stage("accepted", "Accepted", accepted, unique, "of the not duplicated"),
        stage(
            "final",
            "Final selection",
            summary["final"],
            accepted,
            "of the accepted, above the quality cutoff" if cutoff else "of the accepted",
        ),
    ]


def _quality_stages(overview):
    """Quality assessment in numbers (Data Analysis, drawn as the selection's funnel): each count and its share."""
    accepted = overview["accepted"]

    def stage(key, label, count, of="of the accepted"):
        return {
            "key": key,
            "label": label,
            "count": count,
            "share": round(100 * count / accepted) if accepted else None,
            "of": of,
        }

    stages = [
        stage("studies", "Accepted", accepted, ""),
        stage("assessed", "Assessed", overview["assessed"], "of the accepted, every question answered"),
        stage("partly", "Partly assessed", overview["partly"]),
        stage("not_assessed", "Not assessed", overview["not_assessed"]),
    ]
    if overview["cutoff"] is not None:
        stages += [
            stage(
                "above",
                f"Above {overview['cutoff']:g}",
                overview["above_cutoff"],
                "of the accepted, the final selection",
            ),
            stage("at_most", f"At most {overview['cutoff']:g}", overview["at_most_cutoff"]),
        ]
    return stages


def _extraction_stages(choices):
    """Data extraction in numbers (Data Analysis, drawn as the selection's funnel): each count and its share."""
    studies = choices["studies"]

    def stage(key, label, count, of):
        return {
            "key": key,
            "label": label,
            "count": count,
            "share": round(100 * count / studies) if studies else None,
            "of": of,
        }

    return [
        stage("selected", "Final selection", studies, ""),
        stage("done", "Done", choices["done"], "of the final selection"),
        stage("todo", "To do", studies - choices["done"], "of the final selection"),
    ]


# The sections of Data Analysis: the study selection, the quality assessment and the data extraction.
ANALYSIS_SECTIONS = ("selection", "quality", "extraction")


@author_required
@login_required
def data_analysis(request, username, review_name):
    review = get_object_or_404(Review, name=review_name, author__username__iexact=username)
    section = request.GET.get("section") if request.GET.get("section") in ANALYSIS_SECTIONS else "selection"
    context = {"review": review, "section": section}
    if section == "quality":
        overview = analytics.quality_overview(review)
        context.update(quality=overview, stages=_quality_stages(overview))
    elif section == "extraction":
        choices = analytics.extraction_choices(review)
        context.update(
            extraction=choices,
            stages=_extraction_stages(choices),
            has_fields=review.dataextractionfield_set.exists(),
        )
    else:
        summary = analytics.selection_summary(review)
        context.update(
            # The study selection in numbers, and the data of the charts below the first three.
            summary=summary,
            funnel=_selection_funnel(summary, review),
            criteria=analytics.criteria_usage(review),
            years=analytics.studies_by_year(review),
            prisma=analytics.prisma(review),
            exclusion_criteria=codes.criteria(review, SelectionCriteria.EXCLUSION),
            # Rapid reviews: the selection round by round.
            rounds=analytics.selection_funnel(review) if review.is_rapid_review else None,
        )
    return render(request, "conducting/conducting_data_analysis.html", context)


@author_required
@login_required
@require_POST
def save_prisma_settings(request):
    """The exclusion criterion that means "full text not retrieved" in the PRISMA diagram; returns its numbers."""
    try:
        review = analytics.set_prisma_not_retrieved(
            review=request.review, criteria_id=request.POST.get("not-retrieved-criteria-id") or None
        )
    except DomainError as error:
        return HttpResponseBadRequest(str(error))
    return JsonResponse(analytics.prisma(review))


@author_required
@login_required
def articles_selection_chart(request):
    review = get_object_or_404(Review, pk=request.GET["review-id"])
    rows = analytics.selection_by_source(review)
    return HttpResponse(",".join("{source}:{total}:{accepted}".format(**row) for row in rows))


@author_required
@login_required
def articles_per_year(request):
    review = get_object_or_404(Review, pk=request.GET["review-id"])
    rows = analytics.final_selection_by_year(review)
    return HttpResponse(",".join(f"{row['year']}:{row['count']}" for row in rows if row["year"] is not None))


@author_required
@login_required
@require_POST
def add_source_string(request):
    review_id = request.POST.get("review-id")
    review = get_object_or_404(Review, pk=review_id)
    source_ids = request.POST.getlist("source")
    for source_id in source_ids:
        try:
            source = review.sources.get(pk=source_id)
            exists = SearchSession.objects.filter(review=review, source=source).exists()
            if not exists:
                search_session = SearchSession(review=review, source=source)
                search_session.save()
        except Source.DoesNotExist:
            pass
    review.save()
    messages.success(request, "Sources search string successfully added to the review!")
    return redirect(r("search_studies", args=(review.author.username, review.name)))


def _xls_response(filename, columns, rows):
    response = HttpResponse(content_type="application/ms-excel")
    response["Content-Disposition"] = "attachment; filename={0}".format(filename)
    wb = xlwt.Workbook(encoding="utf-8")
    ws = wb.add_sheet("Articles")

    bold = xlwt.XFStyle()
    bold.font.bold = True
    for col_num, column in enumerate(columns):
        ws.write(0, col_num, column, bold)
        ws.col(col_num).width = 2000

    plain = xlwt.XFStyle()
    for row_num, row in enumerate(rows, start=1):
        for col_num, column in enumerate(columns):
            value = row[column]
            if hasattr(value, "tzinfo") and value.tzinfo is not None:
                value = value.replace(tzinfo=None)
            ws.write(row_num, col_num, value, plain)

    wb.save(response)
    return response


@author_required
@login_required
@require_POST
def export_results(request):
    review = get_object_or_404(Review, pk=request.POST.get("review-id"))
    columns, rows = reports.articles_rows(review)
    return _xls_response("articles.xls", columns, rows)


@author_required
@login_required
@require_POST
def export_data_extraction(request):
    review = get_object_or_404(Review, pk=request.POST.get("review-id"))
    columns, rows = reports.extraction_rows(review, evidence=True)
    return _xls_response("data_extraction.xls", columns, rows)
