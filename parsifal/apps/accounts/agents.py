"""
API keys and agents (Settings → API keys). A key either acts as its owner ("myself") or belongs to an agent: an
account of its own that works in the owner's name on every review of the owner, so that what it does is attributed
to it. Keys and agents are managed only by their owner in the browser: a key cannot create keys or agents.

Deactivating an agent revokes its keys and keeps what it recorded; deleting it deletes the account and everything
recorded under it (screening decisions, quality assessments, extracted data) in every review.
"""

from dataclasses import dataclass

from django.contrib.auth.models import User
from django.db import transaction
from django.db.models import Count
from django.utils.text import slugify

from parsifal.apps.accounts.models import Agent, ApiToken
from parsifal.apps.authentication.validators import validate_forbidden_usernames
from parsifal.apps.core.exceptions import NotFound, ValidationError

NAME_LENGTH = 50
USERNAME_LENGTH = 150

DELETION_WARNING = (
    "Deleting an agent permanently deletes its account, its API keys and everything recorded under it in every "
    "review: its screening decisions, quality assessments and extracted data. Studies it imported stay, without an "
    "author. To stop it but keep what it did, deactivate it instead."
)


@dataclass
class KeyCreated:
    token: ApiToken
    raw_key: str  # shown once; only its hash is stored
    agent: Agent | None = None


def _name(value, *, field="name", limit=NAME_LENGTH):
    value = (value or "").strip()
    if not value:
        raise ValidationError(f"{field} is required.", field=field)
    if len(value) > limit:
        raise ValidationError(f"{field} must have at most {limit} characters.", field=field)
    return value


def username_for(name):
    """A free username ``agent-<name>`` (``agent-<name>-2``, … when taken)."""
    base = slugify(f"agent-{name}")[: USERNAME_LENGTH - 6] or "agent"
    candidate, index = base, 1
    while True:
        try:
            validate_forbidden_usernames(candidate)
            free = not User.objects.filter(username__iexact=candidate).exists()
        except Exception:
            free = False
        if free:
            return candidate
        index += 1
        candidate = f"{base}-{index}"


def list_agents(owner):
    return list(Agent.objects.filter(owner=owner).select_related("user"))


def get_agent(owner, agent_id):
    try:
        return Agent.objects.select_related("user").get(owner=owner, pk=agent_id)
    except (Agent.DoesNotExist, ValueError, TypeError):
        raise NotFound(f"Agent {agent_id!r} not found.")


def create_account(owner, name, *, username=None):
    """The agent's account and ``Agent`` row, without keys."""
    name = _name(name)
    user = User(username=username or username_for(name), first_name=name[:150], is_active=True)
    user.set_unusable_password()
    user.save()
    return Agent.objects.create(owner=owner, user=user, name=name)


@transaction.atomic
def create_key(owner, *, name, agent_name=None, agent_id=None):
    """
    A new key named ``name``: of ``owner`` ("myself") when neither ``agent_name`` nor ``agent_id`` is given; of a
    new agent called ``agent_name``; or one more key of the agent ``agent_id`` (which is activated again).
    """
    name = _name(name, limit=100)
    agent = None
    if agent_id not in (None, ""):
        agent = get_agent(owner, agent_id)
        if not agent.user.is_active:
            agent.user.is_active = True
            agent.user.save(update_fields=["is_active"])
    elif agent_name not in (None, ""):
        agent = create_account(owner, agent_name)
    token, raw_key = ApiToken.create_for(agent.user if agent else owner, name)
    return KeyCreated(token=token, raw_key=raw_key, agent=agent)


def keys(owner):
    """Every key of ``owner`` and of its agents, newest first."""
    return ApiToken.objects.filter(user__in=[owner, *(a.user for a in list_agents(owner))]).select_related(
        "user__agent"
    )


def get_key(owner, token_id):
    try:
        return keys(owner).get(pk=token_id)
    except (ApiToken.DoesNotExist, ValueError, TypeError):
        raise NotFound(f"Key {token_id!r} not found.")


@transaction.atomic
def deactivate(owner, agent_id):
    """Revoke every key of the agent and lock its account; what it recorded stays."""
    agent = get_agent(owner, agent_id)
    for token in agent.user.api_tokens.active():
        token.revoke()
    agent.user.is_active = False
    agent.user.save(update_fields=["is_active"])
    return agent


@transaction.atomic
def activate(owner, agent_id):
    """Unlock the agent's account (its revoked keys stay revoked: give it a new key)."""
    agent = get_agent(owner, agent_id)
    agent.user.is_active = True
    agent.user.save(update_fields=["is_active"])
    return agent


def stats(agent):
    """
    What the agent recorded, in all and per review (``reviews``: review id → title and counts): what deleting it
    would remove.
    """
    user = agent.user
    kinds = ("decisions", "quality_assessments", "data_extractions")
    per_review = {}
    for what, rows in (
        ("decisions", user.study_decisions.values_list("review_id", "review__title")),
        (
            "quality_assessments",
            user.qualityassessment_set.values_list("article__review_id", "article__review__title"),
        ),
        ("data_extractions", user.dataextraction_set.values_list("article__review_id", "article__review__title")),
    ):
        for review_id, title, count in rows.order_by().annotate(n=Count("pk")):
            row = per_review.setdefault(review_id, {"title": title, **dict.fromkeys(kinds, 0)})
            row[what] += count
    total = {what: sum(row[what] for row in per_review.values()) for what in kinds}
    return {**total, "active_keys": user.api_tokens.active().count(), "reviews": per_review}


@transaction.atomic
def delete_agent(owner, agent_id):
    """Delete the agent's account and everything under it; returns what was deleted (see ``stats``)."""
    agent = get_agent(owner, agent_id)
    deleted = stats(agent)
    agent.user.delete()  # cascades to the Agent row, its keys, decisions, assessments and extractions
    return deleted
