import json

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.forms.formsets import formset_factory
from django.forms.models import inlineformset_factory
from django.http import Http404, HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse as r
from django.utils.html import escape
from django.views.decorators.http import require_POST

from parsifal.apps.core.exceptions import DomainError
from parsifal.apps.reviews.decorators import author_required
from parsifal.apps.reviews.models import (
    DataExtraction,
    DataExtractionField,
    DataExtractionLookup,
    Keyword,
    QualityAnswer,
    QualityQuestion,
    Question,
    Review,
    SelectionCriteria,
    Source,
)
from parsifal.apps.reviews.planning.forms import KeywordForm, SynonymForm
from parsifal.apps.reviews.services import (
    codes,
    extraction,
    history,
    mapping,
    protocol as protocol_services,
    quality,
    rapid,
    reviews,
)
from parsifal.apps.reviews.services.protocol import KEYWORD, QUESTION, SOURCE, criterion_kind

NEW = ("", "None")  # the id a row's form sends for an object not saved yet


def child(queryset, pk):
    """The review's object with this primary key: 404 when it does not exist or belongs to another review."""
    try:
        return queryset.get(pk=pk)
    except (queryset.model.DoesNotExist, ValueError, TypeError):
        raise Http404


@author_required
@login_required
def planning(request, username, review_name):
    return redirect(r("protocol", args=(username, review_name)))


@author_required
@login_required
def protocol(request, username, review_name):
    review = get_object_or_404(Review, name=review_name, author__username__iexact=username)
    context = {
        "review": review,
        # Each with its code, from its order (services.codes).
        "questions": codes.questions(review),
        "criteria_lists": [
            ("inclusion", "Inclusion Criteria", "I", codes.criteria(review, SelectionCriteria.INCLUSION)),
            ("exclusion", "Exclusion Criteria", "E", codes.criteria(review, SelectionCriteria.EXCLUSION)),
        ],
        "code_prefixes": codes.prefixes(review),
    }
    return render(request, "planning/protocol.html", context)


@author_required
@login_required
def rapid_review_checklist(request, username, review_name):
    """
    Rapid reviews: the checklist of the collaboration with practitioners and of the concessions made to be rapid,
    each with its justification (Cartaxo et al. 2020); the threats to validity are drafted from the concessions.
    """
    review = request.review
    if not review.is_rapid_review:
        raise Http404
    if request.method == "POST":
        try:
            for row in mapping.checklist(review, mapping.RAPID)["items"]:
                key = row["key"]
                applied = request.POST.get(f"applied-{key}") == "on"
                notes = request.POST.get(f"notes-{key}", "").strip()
                if applied != row["applied"] or notes != row["notes"]:
                    mapping.set_checklist_item(review=review, key=key, applied=applied, notes=notes)
            if request.POST.get("action") == "draft":
                added = rapid.draft_threats(review=review, actor=request.user)
                if added:
                    messages.success(
                        request,
                        "The checklist was saved; {0} added to Reporting → Threats to Validity.".format(
                            history.plural(len(added), "threat was", "threats were")
                        ),
                    )
                else:
                    messages.info(request, "The checklist was saved. No new threat: each concession has its threat.")
            else:
                messages.success(request, "The checklist was saved.")
        except DomainError as error:
            messages.error(request, str(error))
        return redirect("rapid_review_checklist", review.author.username, review.name)
    groups = {}
    for row in mapping.checklist(review, mapping.RAPID)["items"]:
        groups.setdefault(row["phase"], []).append(row)
    return render(request, "planning/rapid_review_checklist.html", {"review": review, "groups": groups.items()})


@author_required
@login_required
@require_POST
def save_protocol_fields(request):
    """Fields of the protocol saved together: the practical context and the procedures of a rapid review."""
    fields = {name: request.POST[name] for name in PROTOCOL_FIELDS if name in request.POST}
    try:
        reviews.update_review(review=request.review, **fields)
    except DomainError as error:
        return HttpResponseBadRequest(str(error))
    return HttpResponse()


# The fields save_protocol_fields accepts.
PROTOCOL_FIELDS = (
    "demand",
    "demand_notes",
    "practical_problem",
    "practical_context",
    "stakeholder_roles",
    "started_on",
    "deadline",
    "selection_procedure",
    "synthesis_strategy",
)


@author_required
@login_required
def quality_assessment_checklist(request, username, review_name):
    review = get_object_or_404(Review, name=review_name, author__username__iexact=username)
    context = {
        "review": review,
        "quality_questions": codes.quality_questions(review),
        "code_prefixes": codes.prefixes(review),
    }
    return render(request, "planning/quality_assessment_checklist.html", context)


@author_required
@login_required
def data_extraction_form(request, username, review_name):
    review = get_object_or_404(Review, name=review_name, author__username__iexact=username)
    empty_field = DataExtractionField()
    context = {
        "review": review,
        "empty_field": empty_field,
        "fields": codes.fields(review),
        "code_prefixes": codes.prefixes(review),
    }
    return render(request, "planning/data_extraction_form.html", context)


# ==============================================================================
# OBJECTIVE
# ==============================================================================


@author_required
@login_required
@require_POST
def save_objective(request):
    try:
        objective = request.POST["objective"]
        review = request.review
        if len(objective) > 1000:
            return HttpResponseBadRequest(
                "The review objectives should not exceed 1000 characters. The given objectives have %s characters."
                % len(objective)
            )
        else:
            tracker = reviews.track_review(review, "objective")
            review.objective = objective
            review.save()
            reviews.record_changes(review, tracker)
            return HttpResponse("Your review have been saved successfully!")
    except Exception:
        return HttpResponseBadRequest()


# ==============================================================================
# QUESTION
# ==============================================================================


@author_required
@login_required
@require_POST
def save_question(request):
    """
    Function used via Ajax request only.
    This function takes a review question form and save on the database
    """
    try:
        question_id = request.POST["question-id"]
        description = request.POST["description"]
        review = request.review
        if question_id in NEW:
            question, tracker = Question(review=review, order=review.research_questions.count()), None
        else:
            question = child(review.research_questions, question_id)
            tracker = QUESTION.track(question)
        question.question = description[:500]
        question.save()
        if tracker is None:
            QUESTION.added(review, question)
        else:
            QUESTION.changed(review, tracker)
        codes.code_of(review, question)  # the page numbers the rows again once it is in place
        return render(request, "planning/partial_planning_question.html", {"question": question})
    except Exception:
        return HttpResponseBadRequest()


def save_order(queryset, orders, kind=None, review=None):
    """
    Apply "id:order,id:order" to the review's objects; rows still being added ("None") are skipped. The History
    records the new order as a change to ``kind``.
    """
    before = kind.order(queryset) if kind else None
    with transaction.atomic():
        for item in orders.split(","):
            if item:
                pk, order = item.split(":")
                if pk in NEW:
                    continue
                obj = child(queryset, pk)
                obj.order = int(order)
                obj.save(update_fields=["order"])
    if kind:
        kind.reordered(review, queryset, before)


@author_required
@login_required
@require_POST
def save_question_order(request):
    try:
        save_order(request.review.research_questions, request.POST["orders"], QUESTION, request.review)
        return HttpResponse()
    except Exception:
        return HttpResponseBadRequest()


@author_required
@login_required
@require_POST
def add_or_edit_question(request):
    """
    Function used via Ajax request only.
    This functions adds a new secondary question to the review.
    """
    try:
        question_id = request.POST["question-id"]
        review = request.review
        if question_id in NEW:
            question = Question(review=review)
        else:
            question = child(review.research_questions, question_id)
        return render(request, "planning/partial_planning_question_form.html", {"question": question})
    except Exception:
        return HttpResponseBadRequest()


@author_required
@login_required
@require_POST
def remove_question(request):
    """
    Function used via Ajax request only.
    This function removes a secondary question from the review.
    """
    try:
        question_id = request.POST["question-id"]
        if question_id != "None":
            question = child(request.review.research_questions, question_id)
            QUESTION.removed(request.review, question)
            question.delete()
        return HttpResponse()
    except Exception:
        return HttpResponseBadRequest()


# ==============================================================================
# PICOC
# ==============================================================================


@author_required
@login_required
@require_POST
def save_picoc(request):
    try:
        review = request.review
        tracker = reviews.track_review(review, "population", "intervention", "comparison", "outcome", "context")
        review.population = request.POST["population"][:200]
        review.intervention = request.POST["intervention"][:200]
        review.comparison = request.POST["comparison"][:200]
        review.outcome = request.POST["outcome"][:200]
        review.context = request.POST["context"][:200]
        review.save()
        reviews.record_changes(review, tracker)
        return HttpResponse()
    except Exception:
        return HttpResponseBadRequest()


# ==============================================================================
# KEYWORDS/SYNONYM
# ==============================================================================


def extract_keywords(review, pico):
    if pico == Keyword.POPULATION:
        keywords = review.population
    elif pico == Keyword.INTERVENTION:
        keywords = review.intervention
    elif pico == Keyword.COMPARISON:
        keywords = review.comparison
    elif pico == Keyword.OUTCOME:
        keywords = review.outcome
    else:
        keywords = ""
    keyword_list = keywords.split(",")
    keyword_objects = []
    for term in keyword_list:
        if len(term) > 0:
            keyword = Keyword(review=review, description=term.strip(), related_to=pico)
            if keyword.description not in review.get_keywords().values_list("description", flat=True):
                keyword.save()
                keyword_objects.append(keyword)
    return keyword_objects


@author_required
@login_required
@require_POST
def import_pico_keywords(request):
    try:
        review = request.review
        keywords = []

        keywords += extract_keywords(review, Keyword.POPULATION)
        keywords += extract_keywords(review, Keyword.INTERVENTION)
        keywords += extract_keywords(review, Keyword.COMPARISON)
        keywords += extract_keywords(review, Keyword.OUTCOME)
        protocol_services.record_picoc_keywords(review, keywords)

        html = ""

        for keyword in keywords:
            html += render_to_string("planning/partial_keyword.html", {"keyword": keyword}, request)
        return HttpResponse(html)
    except Exception:
        return HttpResponseBadRequest()


@author_required
@login_required
@require_POST
def remove_keyword(request):
    try:
        keyword = child(request.review.keywords, request.POST["keyword-id"])
        protocol_services.record_keyword_removed(request.review, keyword)
        for synonym in keyword.synonyms.all():
            synonym.delete()
        keyword.delete()
        return HttpResponse()
    except Exception:
        return HttpResponseBadRequest()


@transaction.atomic
@author_required
@login_required
def add_keyword(request):
    review = request.review
    SynonymFormSet = formset_factory(SynonymForm)
    response = {}
    if request.method == "POST":
        form = KeywordForm(request.POST)
        formset = SynonymFormSet(request.POST, prefix="synonym")
        if form.is_valid() and formset.is_valid():
            form.instance.review = review
            keyword = form.save()
            for form in formset:
                if form.instance.description:
                    form.instance.review = review
                    form.instance.synonym_of = keyword
                    form.save()
            synonyms = protocol_services.synonyms_of(keyword)
            changes = [history.change("Synonyms", "", synonyms, "synonyms")] if synonyms else ()
            KEYWORD.added(review, keyword, changes=changes)
            response["status"] = "ok"
            response["html"] = render_to_string("planning/partial_keyword.html", {"keyword": keyword}, request)
            dump = json.dumps(response)
            return HttpResponse(dump, content_type="application/json")
        else:
            response["status"] = "validation_error"
    else:
        form = KeywordForm()
        formset = SynonymFormSet(prefix="synonym")
        response["status"] = "new"
    response["html"] = render_to_string(
        "planning/partial_keyword_form.html",
        {"review": review, "form": form, "formset": formset},
        request,
    )
    dump = json.dumps(response)
    return HttpResponse(dump, content_type="application/json")


@transaction.atomic
@author_required
@login_required
def edit_keyword(request):
    review = request.review
    keyword = child(review.keywords, request.POST.get("keyword-id") or request.GET.get("keyword-id"))

    SynonymFormSet = inlineformset_factory(Keyword, Keyword, SynonymForm, extra=1)
    response = {}
    if request.method == "POST":
        tracker, synonyms = KEYWORD.track(keyword), protocol_services.synonyms_of(keyword)
        form = KeywordForm(request.POST, instance=keyword)
        formset = SynonymFormSet(request.POST, instance=keyword, prefix="synonym")
        if form.is_valid() and formset.is_valid():
            form.instance.review = review
            keyword = form.save()
            for form in formset:
                form.instance.review = review
                form.instance.synonym_of = keyword
            formset.save()
            protocol_services.record_synonyms(review, keyword, tracker, synonyms)
            response["status"] = "ok"
            response["html"] = render_to_string("planning/partial_keyword.html", {"keyword": keyword}, request)
            dump = json.dumps(response)
            return HttpResponse(dump, content_type="application/json")
        else:
            response["status"] = "validation_error"
    else:
        form = KeywordForm(instance=keyword)
        formset = SynonymFormSet(instance=keyword, prefix="synonym")
        response["status"] = "new"
    response["html"] = render_to_string(
        "planning/partial_keyword_form.html",
        {"review": review, "form": form, "formset": formset},
        request,
    )
    dump = json.dumps(response)
    return HttpResponse(dump, content_type="application/json")


# ==============================================================================
# SEARCH STRING
# ==============================================================================


@author_required
@login_required
def generate_search_string(request):
    """
    Function used via Ajax request only.
    Still have to refactor this function. This is just a first approach.
    """
    review = request.review

    keywords = []
    for key, value in Keyword.RELATED_TO:
        synonyms = []
        for keyword in review.keywords.filter(related_to=key, synonym_of=None):
            synonyms.append('"{0}"'.format(keyword.description))
            for synonym in keyword.synonyms.all():
                synonyms.append('"{0}"'.format(synonym.description))
        if any(synonyms):
            keywords.append("({0})".format(" OR ".join(synonyms)))

    return HttpResponse(" AND ".join(keywords))


@author_required
@login_required
@require_POST
def save_generic_search_string(request):
    try:
        search_string = request.POST["search-string"]
        review = request.review
        generic_search_string = review.get_generic_search_string()
        before = generic_search_string.search_string
        generic_search_string.search_string = search_string
        generic_search_string.save()
        protocol_services.record_search_string(review, before, search_string)
        return HttpResponse()
    except Exception:
        return HttpResponseBadRequest()


# ==============================================================================
# SOURCE
# ==============================================================================


def html_source(source):
    html = '<tr source-id="' + str(source.id) + '"><td>' + escape(source.name) + "</td>"
    if source.url:
        html += '<td><a href="' + escape(source.url) + '" target="_blank">' + escape(source.url) + "</a></td>"
    else:
        html += "<td>" + escape(source.url) + "</td>"
    if source.is_default:
        html += '<td class="text-right"><span data-toggle="tooltip" data-placement="top" data-container="body" title="It\'s not possible to edit Digital Library\'s details"><button type="button" class="btn btn-sm btn-warning" disabled>edit</button></span> <button type="button" class="btn btn-danger btn-sm js-start-remove">remove</a></td></tr>'  # noqa
    else:
        html += '<td class="text-right"><button type="button" class="btn btn-sm btn-warning btn-edit-source"><span class="glyphicon glyphicon-pencil"></span> edit</button> <button type="button" class="btn btn-danger btn-sm js-start-remove"><span class="glyphicon glyphicon-trash"></span> remove</a></td></tr>'  # noqa
    return html


@author_required
@login_required
@require_POST
def save_source(request):
    """
    Function used via Ajax request only.
    This function adds a new source to the source list of the review.
    To add the source successfully the logged in user must be the author or a co-author
    of the review.
    If the request receives a source_id, that means the source already exist so the function
    will just edit the existing source and save the model.
    """
    try:
        source_id = request.POST["source-id"]
        name = request.POST["name"][:100]
        url = request.POST["url"][:200]
        if source_id:
            source = protocol_services.update_source(review=request.review, source_id=source_id, name=name, url=url)
        else:
            source = protocol_services.create_source(review=request.review, name=name, url=url)
        return HttpResponse(html_source(source))
    except DomainError as error:
        return HttpResponseBadRequest(str(error))
    except Exception:
        return HttpResponseBadRequest()


@author_required
@login_required
@require_POST
def remove_source_from_review(request):
    """Detach one of the review's sources (a custom source is deleted, with the review's studies from it)."""
    try:
        protocol_services.detach_source(review=request.review, source_id=request.POST["source-id"])
        return HttpResponse()
    except Exception:
        return HttpResponseBadRequest()


@author_required
@login_required
def suggested_sources(request):
    try:
        review = request.review
        default_sources = Source.objects.filter(is_default=True)
        sources = filter(lambda s: s not in review.sources.all(), default_sources)
        return_html = ""
        for source in sources:
            return_html += (
                '''
            <tr>
              <td>
                <input type="checkbox" value="'''
                + str(source.id)
                + """" name="source-id">
              </td>
              <td>"""
                + escape(source.name)
                + '''</td>
              <td>
                <a href="'''
                + escape(source.url)
                + """" target="_blank">"""
                + escape(source.url)
                + """</a>
              </td>
            </tr>"""
            )
        return HttpResponse(return_html)
    except Exception:
        return HttpResponseBadRequest()


@author_required
@login_required
@require_POST
def add_suggested_sources(request):
    try:
        source_ids = request.POST.getlist("source-id")
        review = request.review
        return_html = ""
        for source_id in source_ids:
            source = child(Source.objects.filter(is_default=True), source_id)
            if not review.sources.filter(pk=source.pk).exists():
                review.sources.add(source)
                SOURCE.added(review, source)
            return_html += html_source(source)
        review.save()
        return HttpResponse(return_html)
    except Exception:
        return HttpResponseBadRequest()


# ==============================================================================
# INCLUSION/EXCLUSION CRITERIA
# ==============================================================================


@author_required
@login_required
@require_POST
def add_criteria(request):
    """A new criterion (``criteria``, of ``criteria-type`` I or E), last of its list; returns its row."""
    try:
        criteria = protocol_services.add_criteria(
            review=request.review,
            description=request.POST.get("criteria", ""),
            criteria_type=request.POST.get("criteria-type"),
        )
    except DomainError as error:
        return HttpResponseBadRequest(str(error))
    codes.code_of(request.review, criteria)
    return render(request, "planning/partial_criteria.html", {"criteria": criteria})


@author_required
@login_required
@require_POST
def save_criteria(request):
    """A criterion's new description (``criteria-id``, ``criteria``); returns its row."""
    try:
        criteria = protocol_services.update_criteria(
            review=request.review,
            criteria_id=request.POST.get("criteria-id"),
            description=request.POST.get("criteria", ""),
        )
    except DomainError as error:
        return HttpResponseBadRequest(str(error))
    codes.code_of(request.review, criteria)
    return render(request, "planning/partial_criteria.html", {"criteria": criteria})


@author_required
@login_required
@require_POST
def save_criteria_order(request):
    """The order of a list of criteria (``ids``: "3,1,2", all of one type), which gives them their codes."""
    try:
        ids = [int(pk) for pk in request.POST.get("ids", "").split(",") if pk]
        protocol_services.reorder_criteria(review=request.review, ordered_ids=ids)
    except (DomainError, ValueError) as error:
        return HttpResponseBadRequest(str(error))
    return HttpResponse()


@author_required
@login_required
@require_POST
def save_inclusion_rule(request):
    """Whether a study must meet all the inclusion criteria or at least one (Include and Screen with AI follow it)."""
    review = request.review
    try:
        reviews.update_review(review=review, inclusion_rule=request.POST.get("inclusion-rule"))
    except DomainError as error:
        return HttpResponseBadRequest(str(error))
    return HttpResponse(review.get_inclusion_rule_display())


@author_required
@login_required
@require_POST
def save_snowballing(request):
    """
    The protocol's snowballing (Snowballing section): on or off, its directions and how many iterations (empty: no
    limit). Conducting shows the Snowballing tab only when it is on.
    """
    try:
        reviews.update_review(
            review=request.review,
            snowballing=request.POST.get("snowballing") == "on",
            snowballing_directions=request.POST.get("snowballing-directions"),
            snowballing_iterations=request.POST.get("snowballing-iterations", ""),
        )
    except DomainError as error:
        return HttpResponseBadRequest(str(error))
    return HttpResponse()


@author_required
@login_required
@require_POST
def remove_criteria(request):
    try:
        criteria = [child(request.review.selectioncriteria_set, pk) for pk in request.POST["criteria-ids"].split(",")]
        for item in criteria:
            criterion_kind(item).removed(request.review, item)
            item.delete()
        return HttpResponse()
    except Exception:
        return HttpResponseBadRequest()


# ==============================================================================
# QUALITY ASSESSMENT FUNCTIONS
# ==============================================================================


@author_required
@login_required
def add_quality_assessment_question(request):
    try:
        quality_question = QualityQuestion()
        return render(
            request,
            "planning/partial_quality_assessment_question_form.html",
            {"quality_question": quality_question},
        )
    except Exception:
        return HttpResponseBadRequest()


@author_required
@login_required
def edit_quality_assessment_question(request):
    try:
        quality_question = child(request.review.qualityquestion_set, request.GET["quality-question-id"])
        return render(
            request,
            "planning/partial_quality_assessment_question_form.html",
            {"quality_question": quality_question},
        )
    except Exception:
        return HttpResponseBadRequest()


@author_required
@login_required
@require_POST
def save_quality_assessment_question(request):
    try:
        description = request.POST["description"]
        quality_question_id = request.POST["quality-question-id"]

        review = request.review

        if quality_question_id in NEW:
            quality_question = QualityQuestion(review=review, order=review.qualityquestion_set.count())
            tracker = None
        else:
            quality_question = child(review.qualityquestion_set, quality_question_id)
            tracker = quality.QUESTION.track(quality_question)

        quality_question.description = description
        quality_question.save()
        if tracker is None:
            quality.QUESTION.added(review, quality_question)
        else:
            quality.QUESTION.changed(review, tracker)
        codes.code_of(review, quality_question)

        return render(
            request,
            "planning/partial_quality_assessment_question.html",
            {"quality_question": quality_question},
        )
    except Exception:
        return HttpResponseBadRequest()


@author_required
@login_required
@require_POST
def save_quality_assessment_question_order(request):
    try:
        save_order(request.review.qualityquestion_set, request.POST["orders"], quality.QUESTION, request.review)
        return HttpResponse()
    except Exception:
        return HttpResponseBadRequest()


@author_required
@login_required
@require_POST
def remove_quality_assessment_question(request):
    try:
        quality_question = child(request.review.qualityquestion_set, request.POST["quality-question-id"])
        quality.QUESTION.removed(request.review, quality_question)
        quality_question.delete()
        return HttpResponse()
    except Exception:
        return HttpResponseBadRequest()


@author_required
@login_required
def add_quality_assessment_answer(request):
    try:
        quality_answer = QualityAnswer()
        return render(
            request,
            "planning/partial_quality_assessment_answer_form.html",
            {"quality_answer": quality_answer},
        )
    except Exception:
        return HttpResponseBadRequest()


@author_required
@login_required
def edit_quality_assessment_answer(request):
    try:
        quality_answer = child(request.review.qualityanswer_set, request.GET["quality-answer-id"])
        return render(
            request,
            "planning/partial_quality_assessment_answer_form.html",
            {"quality_answer": quality_answer},
        )
    except Exception:
        return HttpResponseBadRequest()


@author_required
@login_required
@require_POST
def save_quality_assessment_answer(request):
    try:
        description = request.POST["description"]
        weight = request.POST["weight"]
        quality_answer_id = request.POST["quality-answer-id"]

        weight = weight.replace(",", ".")
        try:
            weight = float(weight)
        except Exception:
            weight = 0.0

        review = request.review

        if quality_answer_id in NEW:
            quality_answer, tracker = QualityAnswer(review=review), None
        else:
            quality_answer = child(review.qualityanswer_set, quality_answer_id)
            tracker = quality.ANSWER.track(quality_answer)

        quality_answer.description = description
        quality_answer.weight = weight
        quality_answer.save()
        if tracker is None:
            quality.ANSWER.added(review, quality_answer)
        else:
            quality.ANSWER.changed(review, tracker)

        return render(
            request,
            "planning/partial_quality_assessment_answer.html",
            {"quality_answer": quality_answer},
        )
    except Exception:
        return HttpResponseBadRequest()


@author_required
@login_required
@require_POST
def remove_quality_assessment_answer(request):
    try:
        quality_answer = child(request.review.qualityanswer_set, request.POST["quality-answer-id"])
        quality.ANSWER.removed(request.review, quality_answer)
        quality_answer.delete()
        return HttpResponse()
    except Exception:
        return HttpResponseBadRequest()


@author_required
@login_required
@require_POST
def add_suggested_answer(request):
    try:
        review = request.review
        if not review.get_quality_assessment_answers():
            html_answers, answers = "", []
            for answer, value in QualityAnswer.SUGGESTED_ANSWERS:
                quality_answer = QualityAnswer(review=review, description=answer, weight=value)
                quality_answer.save()
                answers.append(quality_answer)
                html_answers += """<tr oid="{0}">
                  <td>{1}</td>
                  <td>{2}</td>
                  <td>
                    <button type="button" class="btn btn-warning btn-sm btn-edit-quality-answer">edit</button>
                    <button type="button" class="btn btn-danger btn-sm btn-remove-quality-answer">remove</button>
                  </td>
                </tr>""".format(
                    quality_answer.id, quality_answer.description, quality_answer.weight
                )
            quality.record_suggested_answers(review, answers)
            return HttpResponse(html_answers)
        else:
            return HttpResponseBadRequest()
    except Exception:
        return HttpResponseBadRequest()


@author_required
@login_required
def calculate_max_score(request):
    try:
        max_score = request.review.calculate_quality_assessment_max_score()
        return HttpResponse(max_score)
    except Exception:
        return HttpResponseBadRequest()


@author_required
@login_required
@require_POST
def save_cutoff_score(request):
    try:
        cutoff_score = request.POST["cutoff-score"]
        review = request.review
        tracker = reviews.track_review(review, "quality_assessment_cutoff_score")
        review.quality_assessment_cutoff_score = float(cutoff_score)
        review.save()
        reviews.record_changes(review, tracker)
        return HttpResponse("Cutoff score saved successfully!")
    except Exception:
        return HttpResponseBadRequest("Invalid value.")


# =====================================================================================================================
# DATA EXTRACTION
# =====================================================================================================================


@author_required
@login_required
def add_new_data_extraction_field(request):
    field = DataExtractionField()
    return render(request, "planning/partial_data_extraction_field_form.html", {"field": field})


@author_required
@login_required
def edit_data_extraction_field(request):
    field = codes.code_of(request.review, child(request.review.dataextractionfield_set, request.GET.get("field-id")))
    return render(request, "planning/partial_data_extraction_field_form.html", {"field": field})


@author_required
@login_required
@require_POST
def save_data_extraction_field(request):
    try:
        description = request.POST["description"]
        field_type = request.POST["field-type"]
        lookup_values = request.POST["lookup-values"]
        field_id = request.POST["field-id"]

        if not field_type and not description:
            return HttpResponseBadRequest("Description and Type are required fields.")

        lookup_values = lookup_values.split("\n")
        lookup_values = list(set(lookup_values))

        for i in range(0, len(lookup_values)):
            lookup_values[i] = lookup_values[i].strip()

        review = request.review

        cleared = 0
        if field_id in NEW:
            field, tracker = DataExtractionField(review=review, order=review.dataextractionfield_set.count()), None
        else:
            field = child(review.dataextractionfield_set, field_id)
            tracker, options = extraction.FIELD.track(field), extraction.options_of(field)
            if field.field_type != field_type:
                cleared = DataExtraction.objects.filter(field=field).count()
                try:
                    data_extractions = DataExtraction.objects.filter(field=field)
                    for data_extraction in data_extractions:
                        data_extraction.value = ""
                        data_extraction.select_values.clear()
                        data_extraction.save()
                except Exception:
                    pass

        field.description = description
        field.field_type = field_type
        field.save()

        if field.is_select_field():
            for value in lookup_values:
                if value:
                    DataExtractionLookup.objects.get_or_create(field=field, value=value)
            for select_value in field.get_select_values():
                if select_value.value not in lookup_values:
                    select_value.delete()
        else:
            for select_value in field.get_select_values():
                select_value.delete()
        if tracker is None:
            extraction.FIELD.added(review, field, changes=extraction.options_change([], extraction.options_of(field)))
        else:
            extraction.record_field_changed(review, field, tracker, options, cleared)
        codes.code_of(review, field)
        return render(request, "planning/partial_data_extraction_field.html", {"field": field})
    except Exception:
        return HttpResponseBadRequest()


@author_required
@login_required
@require_POST
def save_data_extraction_field_order(request):
    try:
        save_order(request.review.dataextractionfield_set, request.POST["orders"], extraction.FIELD, request.review)
        return HttpResponse()
    except Exception:
        return HttpResponseBadRequest()


@author_required
@login_required
@require_POST
def remove_data_extraction_field(request):
    try:
        field = child(request.review.dataextractionfield_set, request.POST["field-id"])
        extraction.record_field_removed(request.review, field)
        select_values = field.get_select_values()
        for select_value in select_values:
            select_value.delete()
        field.delete()
        return HttpResponse()
    except Exception:
        return HttpResponseBadRequest()
