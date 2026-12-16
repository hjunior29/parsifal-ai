"""
The study list's filters, combined: each filter narrows the list (AND); the values given to one filter widen it (OR).
The same filters serve the study list of Study Selection, the API (``GET /reviews/{id}/articles`` and the
``match_*`` of the bulk actions) and so the CLI and MCP.

Each filter is a query parameter, its value text:

==================  =================================================================================================
``status``          U, A, R, D (several: ``U,R``)
``criteria``        criterion ids, ``I`` (any inclusion criterion), ``E`` (any exclusion one), ``none`` (no criterion)
``full_text``       ``yes`` (has a PDF) or ``no``
``abstract``        ``yes`` or ``no``
``doi``             ``yes`` or ``no``
``comments``        ``yes`` or ``no``
``year_from``       a year; ``year_to`` too (both included)
``document_type``   document types (several: separated by ``|``); ``none``, studies without one
``language``        languages (separated by ``|``); ``none``, studies without one
``journal``         journal contains this (ignoring case)
``origin``          ``search`` (imported from a source) or ``snowballing``
``ai``              ``screened`` (an AI run answered about it) or ``unscreened``
``ai_min``          AI relevance at least this percent (0–100); ``ai_max``, at most
``decided_by``      user ids: a decision by any of them (at any stage)
``pending_for``     user ids: no decision by any of them yet
``included_by``     user ids: accepted by any of them; ``excluded_by``: rejected by any of them
``conflict``        ``yes``: reviewers disagree (accept and reject at the same stage)
==================  =================================================================================================
"""

import re
from dataclasses import dataclass, field, fields

from django.contrib.auth import get_user_model
from django.db.models import Exists, OuterRef, Q

from parsifal.apps.core.exceptions import ValidationError
from parsifal.apps.reviews.models import Article, SelectionCriteria, StudyDecision

YES, NO = "yes", "no"
NONE = "none"
SEARCH, SNOWBALLING = "search", "snowballing"
SCREENED, UNSCREENED = "screened", "unscreened"
STATUSES = (Article.UNCLASSIFIED, Article.ACCEPTED, Article.REJECTED, Article.DUPLICATED)
LIST_SEPARATOR = re.compile(r"[,|]")


@dataclass
class StudyFilters:
    status: list = field(default_factory=list)
    criteria: list = field(default_factory=list)
    full_text: str = ""
    abstract: str = ""
    doi: str = ""
    comments: str = ""
    year_from: int | None = None
    year_to: int | None = None
    document_type: list = field(default_factory=list)
    language: list = field(default_factory=list)
    journal: str = ""
    origin: str = ""
    ai: str = ""
    ai_min: int | None = None
    ai_max: int | None = None
    decided_by: list = field(default_factory=list)
    pending_for: list = field(default_factory=list)
    included_by: list = field(default_factory=list)
    excluded_by: list = field(default_factory=list)
    conflict: str = ""

    def __bool__(self):
        return any(getattr(self, item.name) not in (None, "", []) for item in fields(self))

    def params(self):
        """The filters as query parameters (only those given), the way ``parse`` reads them."""
        out = {}
        for item in fields(self):
            value = getattr(self, item.name)
            if value in (None, "", []):
                continue
            if isinstance(value, list):
                separator = "|" if item.name in TEXT_LISTS else ","
                value = separator.join(str(part) for part in value)
            out[item.name] = str(value)
        return out


TEXT_LISTS = ("document_type", "language")
PARAMS = tuple(item.name for item in fields(StudyFilters))


def _get(params, name):
    value = params.get(name)
    return "" if value is None else str(value).strip()


def _items(params, name, separator=LIST_SEPARATOR):
    raw = params.getlist(name) if hasattr(params, "getlist") else [params.get(name)]
    items = []
    for value in raw:
        if value is None:
            continue
        for part in separator.split(str(value)) if separator else [str(value)]:
            part = part.strip()
            if part and part not in items:
                items.append(part)
    return items


def _choice(params, name, choices):
    value = _get(params, name).lower()
    if value and value not in choices:
        raise ValidationError(f"{name} must be one of: {', '.join(choices)}.", field=name)
    return value


def _int(params, name, low=None, high=None):
    value = _get(params, name)
    if not value:
        return None
    try:
        number = int(value)
    except ValueError:
        raise ValidationError(f"{name} must be a whole number.", field=name)
    if (low is not None and number < low) or (high is not None and number > high):
        raise ValidationError(f"{name} must be between {low} and {high}.", field=name)
    return number


def _ids(params, name):
    items = _items(params, name)
    if not all(item.isdigit() for item in items):
        raise ValidationError(f"{name} must be user ids.", field=name)
    return [int(item) for item in items]


def parse(params):
    """The filters in ``params`` (a QueryDict or a dict of query parameters); ``ValidationError`` if one is wrong."""
    statuses = [item.upper() for item in _items(params, "status") if item.upper() != "ALL"]
    for status in statuses:
        if status not in STATUSES:
            raise ValidationError("status must be U, A, R or D.", field="status")
    criteria = []
    for item in _items(params, "criteria"):
        if item.isdigit():
            criteria.append(int(item))
        elif item.upper() in (SelectionCriteria.INCLUSION, SelectionCriteria.EXCLUSION):
            criteria.append(item.upper())
        elif item.lower() == NONE:
            criteria.append(NONE)
        else:
            raise ValidationError("criteria must be criterion ids, I, E or none.", field="criteria")
    return StudyFilters(
        status=statuses,
        criteria=criteria,
        full_text=_choice(params, "full_text", (YES, NO)),
        abstract=_choice(params, "abstract", (YES, NO)),
        doi=_choice(params, "doi", (YES, NO)),
        comments=_choice(params, "comments", (YES, NO)),
        year_from=_int(params, "year_from", 0, 9999),
        year_to=_int(params, "year_to", 0, 9999),
        document_type=_items(params, "document_type", re.compile(r"\|")),
        language=_items(params, "language", re.compile(r"\|")),
        journal=_get(params, "journal"),
        origin=_choice(params, "origin", (SEARCH, SNOWBALLING)),
        ai=_choice(params, "ai", (SCREENED, UNSCREENED)),
        ai_min=_int(params, "ai_min", 0, 100),
        ai_max=_int(params, "ai_max", 0, 100),
        decided_by=_ids(params, "decided_by"),
        pending_for=_ids(params, "pending_for"),
        included_by=_ids(params, "included_by"),
        excluded_by=_ids(params, "excluded_by"),
        conflict=_choice(params, "conflict", (YES,)),
    )


def _blank(name):
    return Q(**{f"{name}__isnull": True}) | Q(**{name: ""})


def _presence(queryset, value, condition):
    if value == YES:
        return queryset.filter(condition)
    if value == NO:
        return queryset.exclude(condition)
    return queryset


def _in_text(name, values):
    """``name`` is one of ``values`` (ignoring case), ``none`` standing for an empty one."""
    condition = Q(pk__in=[])
    for value in values:
        condition |= _blank(name) if value.lower() == NONE else Q(**{f"{name}__iexact": value})
    return condition


def apply(queryset, filters):
    """
    ``queryset`` (the review's articles) narrowed by ``filters``. The AI relevance needs the ``ai_relevance``
    annotation of ``ai_screening.with_relevance`` (``studies.list_articles`` adds it).
    """
    if not filters:
        return queryset
    if filters.status:
        queryset = queryset.filter(status__in=filters.status)
    if filters.criteria:
        condition = Q(pk__in=[])
        for item in filters.criteria:
            if item == NONE:
                condition |= Q(selection_criteria__isnull=True)
            elif isinstance(item, int):
                condition |= Q(selection_criteria_id=item)
            else:
                condition |= Q(selection_criteria__criteria_type=item)
        queryset = queryset.filter(condition)
    queryset = _presence(queryset, filters.full_text, Q(pdf__isnull=False))
    queryset = _presence(queryset, filters.abstract, ~_blank("abstract"))
    queryset = _presence(queryset, filters.doi, ~_blank("doi"))
    queryset = _presence(queryset, filters.comments, ~_blank("comments"))
    if filters.year_from is not None:
        queryset = queryset.filter(year_int__gte=filters.year_from)
    if filters.year_to is not None:
        queryset = queryset.filter(year_int__lte=filters.year_to)
    if filters.document_type:
        queryset = queryset.filter(_in_text("document_type", filters.document_type))
    if filters.language:
        queryset = queryset.filter(_in_text("language", filters.language))
    if filters.journal:
        queryset = queryset.filter(journal__icontains=filters.journal)
    if filters.origin == SNOWBALLING:
        queryset = queryset.filter(snowball_collection__isnull=False)
    elif filters.origin == SEARCH:
        queryset = queryset.filter(snowball_collection__isnull=True)
    if filters.ai == SCREENED:
        queryset = queryset.filter(ai_phase__isnull=False)
    elif filters.ai == UNSCREENED:
        queryset = queryset.filter(ai_phase__isnull=True)
    if filters.ai_min is not None:
        queryset = queryset.filter(ai_relevance__gte=filters.ai_min / 100)
    if filters.ai_max is not None:
        queryset = queryset.filter(ai_relevance__lte=filters.ai_max / 100)
    decisions = StudyDecision.objects.filter(article=OuterRef("pk"))
    if filters.decided_by:
        queryset = queryset.filter(Exists(decisions.filter(user_id__in=filters.decided_by)))
    if filters.pending_for:
        queryset = queryset.exclude(Exists(decisions.filter(user_id__in=filters.pending_for)))
    if filters.included_by:
        queryset = queryset.filter(Exists(decisions.filter(user_id__in=filters.included_by, status=Article.ACCEPTED)))
    if filters.excluded_by:
        queryset = queryset.filter(Exists(decisions.filter(user_id__in=filters.excluded_by, status=Article.REJECTED)))
    if filters.conflict == YES:
        rejected = StudyDecision.objects.filter(
            article=OuterRef(OuterRef("pk")), stage=OuterRef("stage"), status=Article.REJECTED
        )
        accepted = decisions.filter(status=Article.ACCEPTED).filter(Exists(rejected))
        queryset = queryset.filter(Exists(accepted))
    return queryset


def options(review):
    """What the filters of the study list offer for ``review``: its criteria, reviewers, document types, languages."""
    from parsifal.apps.reviews.services import codes

    def distinct(name):
        values = review.article_set.exclude(_blank(name)).order_by(name).values_list(name, flat=True).distinct()
        seen, out = set(), []
        for value in values:
            key = value.strip().lower()
            if key and key not in seen:
                seen.add(key)
                out.append(value.strip())
        return out

    User = get_user_model()
    members = list(review.members())
    decided = set(StudyDecision.objects.filter(review=review).values_list("user_id", flat=True).distinct())
    known = {user.pk for user in members}
    members += list(User.objects.filter(pk__in=decided - known).order_by("username"))
    return {
        "criteria": [
            {"id": item.pk, "code": item.code, "type": item.criteria_type, "description": item.description}
            for item in codes.criteria(review)
        ],
        "reviewers": [{"id": user.pk, "name": user.get_full_name() or user.username} for user in members],
        "document_types": distinct("document_type"),
        "languages": distinct("language"),
    }


def chips(filters, options):
    """
    The filters of the study list as its "chips", in the order of the "+ Filter" menu: each with its ``key``,
    ``label``, ``group``, ``kind`` (multi: checkboxes; choice: a select; range: two numbers; text; flag: no value),
    whether it is ``active`` and what it shows (``choices``, ``value``, ``low``, ``high``). The query parameters of a
    chip are its key, or for a range ``params`` (from, to).
    """
    reviewers = [(item["id"], item["name"], "") for item in options["reviewers"]]

    def multi(key, label, group, choices, separator=","):
        chosen = [str(value) for value in getattr(filters, key)]
        return {
            "key": key,
            "label": label,
            "group": group,
            "kind": "multi",
            "separator": separator,
            "active": bool(chosen),
            "choices": [
                {"value": str(value), "label": text, "title": title, "checked": str(value) in chosen}
                for value, text, title in choices
            ],
        }

    def choice(key, label, group, choices):
        value = getattr(filters, key)
        return {
            "key": key,
            "label": label,
            "group": group,
            "kind": "choice",
            "active": bool(value),
            "value": value,
            "choices": [{"value": item, "label": text} for item, text in choices],
        }

    def number_range(key, label, group, low, high, limits):
        low_value, high_value = getattr(filters, low), getattr(filters, high)
        return {
            "key": key,
            "label": label,
            "group": group,
            "kind": "range",
            "params": (low, high),
            "limits": limits,
            "active": low_value is not None or high_value is not None,
            "low": "" if low_value is None else low_value,
            "high": "" if high_value is None else high_value,
        }

    yes_no = ((YES, "yes"), (NO, "no"))
    texts = lambda values: [(value, value, "") for value in values] + [(NONE, "(none)", "")]  # noqa: E731
    criteria = [
        (item["id"], item["code"] or item["description"][:30], item["description"]) for item in options["criteria"]
    ]
    criteria += [
        (SelectionCriteria.INCLUSION, "any inclusion", ""),
        (SelectionCriteria.EXCLUSION, "any exclusion", ""),
        (NONE, "none", ""),
    ]
    selection, study, people, ai = "Selection", "Study", "Reviewers", "AI"
    return [
        multi(
            "status",
            "Status",
            selection,
            [
                (Article.UNCLASSIFIED, "Unclassified", ""),
                (Article.ACCEPTED, "Accepted", ""),
                (Article.REJECTED, "Rejected", ""),
                (Article.DUPLICATED, "Duplicated", ""),
            ],
        ),
        multi("criteria", "Criterion", selection, criteria),
        {
            "key": "conflict",
            "label": "Reviewers disagree",
            "group": selection,
            "kind": "flag",
            "active": filters.conflict == YES,
        },
        choice("full_text", "Full text (PDF)", study, ((YES, "uploaded"), (NO, "missing"))),
        choice("abstract", "Abstract", study, yes_no),
        choice("doi", "DOI", study, yes_no),
        choice("comments", "Comments", study, yes_no),
        number_range("year", "Year", study, "year_from", "year_to", (0, 9999)),
        multi("document_type", "Document type", study, texts(options["document_types"]), "|"),
        multi("language", "Language", study, texts(options["languages"]), "|"),
        {
            "key": "journal",
            "label": "Journal contains",
            "group": study,
            "kind": "text",
            "active": bool(filters.journal),
            "value": filters.journal,
        },
        choice("origin", "Origin", study, ((SEARCH, "imported from a source"), (SNOWBALLING, "snowballing"))),
        multi("decided_by", "Decided by", people, reviewers),
        multi("pending_for", "Not decided by", people, reviewers),
        multi("included_by", "Accepted by", people, reviewers),
        multi("excluded_by", "Rejected by", people, reviewers),
        choice("ai", "AI screening", ai, ((SCREENED, "screened"), (UNSCREENED, "not screened"))),
        number_range("ai_relevance", "AI relevance (%)", ai, "ai_min", "ai_max", (0, 100)),
    ]
