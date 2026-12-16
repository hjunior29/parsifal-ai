from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db import transaction
from django.http import FileResponse
from django.shortcuts import redirect, render
from django.urls import reverse as r
from django.utils.text import slugify
from django.utils.translation import gettext
from django.views import View

from parsifal.apps.accounts import agents as agent_services
from parsifal.apps.core.exceptions import DomainError
from parsifal.apps.core.models import files_are_local, files_storage
from parsifal.apps.reviews.decorators import main_author_required
from parsifal.apps.reviews.mixins import MainAuthorRequiredMixin, ReviewMixin
from parsifal.apps.reviews.models import Review
from parsifal.apps.reviews.services import codes, review_backups, reviews as review_services, selection
from parsifal.apps.reviews.settings.forms import ReviewSettingsForm


@main_author_required
@login_required
def settings(request, username, review_name):
    review = Review.objects.get(name=review_name, author__username__iexact=username)
    if request.method == "POST":
        tracker = review_services.track_review(review, "name", "review_type")
        form = ReviewSettingsForm(request.POST, instance=review)
        if form.is_valid():
            name = slugify(form.instance.name)
            unique_name = name
            if unique_name != review_name:
                i = 0
                while Review.objects.filter(name=unique_name, author__username=review.author.username):
                    i = i + 1
                    unique_name = "{0}-{1}".format(name, i)
            form.instance.name = unique_name
            review = form.save()
            review_services.record_changes(review, tracker)
            messages.success(request, "Review was saved successfully.")
            return redirect(r("settings", args=(review.author.username, unique_name)))
    else:
        form = ReviewSettingsForm(instance=review)
    context = {"review": review, "form": form, "reset": selection.reset_summary(review)}
    return render(request, "settings/review_settings.html", context)


class ResetSelectionView(LoginRequiredMixin, MainAuthorRequiredMixin, ReviewMixin, View):
    """Danger zone: back to the start of study selection, deleting the decisions of the reviewers checked."""

    def post(self, request, *args, **kwargs):
        try:
            done = selection.reset(
                review=self.review, actor=request.user, reviewer_ids=request.POST.getlist("reviewer_ids")
            )
        except DomainError as error:
            messages.error(request, str(error))
            return redirect("settings", self.review.author.username, self.review.name)
        unclassified, deleted = done["unclassified"], done["decisions_deleted"]
        message = f"The study selection was reset: {unclassified} stud{'y is' if unclassified == 1 else 'ies are'} "
        message += "unclassified again"
        if deleted:
            message += f", {deleted} decision{'' if deleted == 1 else 's'} deleted"
        if done["runs_discarded"]:
            message += ", the AI screening run in progress was discarded"
        messages.success(request, message + ".")
        return redirect("study_selection", self.review.author.username, self.review.name)


class DeleteReviewView(LoginRequiredMixin, MainAuthorRequiredMixin, ReviewMixin, View):
    @transaction.atomic()
    def post(self, request, *args, **kwargs):
        sources = self.review.sources.all()
        for source in sources:
            if not source.is_default:
                self.review.sources.remove(source)
                source.delete()
        self.review.delete()
        messages.success(request, gettext("The review was deleted with success."))
        return redirect(request.user)


class ManageAccessView(LoginRequiredMixin, MainAuthorRequiredMixin, ReviewMixin, View):
    """
    Who works on the review: the main author, co-authors and the main author's AI agents, which work on every review
    of their owner with its API keys. Agents are created and managed in Settings → API keys.
    """

    template_name = "settings/manage_access.html"

    def get(self, request, *args, **kwargs):
        agents = []
        for agent in agent_services.list_agents(self.review.author):
            stats = agent_services.stats(agent)
            here = stats["reviews"].get(
                self.review.pk, {"decisions": 0, "quality_assessments": 0, "data_extractions": 0}
            )
            agents.append({"agent": agent, "here": here, "active_keys": stats["active_keys"]})
        context = {"review": self.review, "agents": agents, "co_authors": self.review.co_authors.all()}
        return render(request, self.template_name, context)


class ReviewBackupsView(LoginRequiredMixin, MainAuthorRequiredMixin, ReviewMixin, View):
    """
    The review's backups kept on the server: back it up now, add a backup file, download one, restore one over the
    review (what it has now is backed up first) or delete one.
    """

    template_name = "settings/review_backups.html"

    def get(self, request, *args, **kwargs):
        context = {
            "review": self.review,
            "backups": review_backups.list_backups(self.review, request.user),
            "keep": review_backups.keep(),
        }
        return render(request, self.template_name, context)

    def post(self, request, *args, **kwargs):
        action = request.POST.get("action")
        try:
            if action == "create":
                review_backups.create_backup(review=self.review, actor=request.user)
                messages.success(request, gettext("The review was backed up."))
            elif action == "upload":
                upload = request.FILES.get("file")
                if upload is None:
                    raise DomainError(gettext("Choose a backup file."))
                review_backups.upload_backup(
                    review=self.review, actor=request.user, filename=upload.name, content=upload.read()
                )
                messages.success(request, gettext("The backup file was added to the list."))
            elif action == "restore":
                review_backups.restore_backup(
                    review=self.review, actor=request.user, backup_id=request.POST.get("backup_id")
                )
                messages.success(
                    request, gettext("The review was restored. What it had before is the first backup of the list.")
                )
            elif action == "delete":
                review_backups.delete_backup(
                    review=self.review, actor=request.user, backup_id=request.POST.get("backup_id")
                )
                messages.success(request, gettext("The backup was deleted."))
        except DomainError as error:
            messages.error(request, str(error))
        return redirect("review_backups", self.review.author.username, self.review.name)


class DownloadReviewBackupView(LoginRequiredMixin, MainAuthorRequiredMixin, ReviewMixin, View):
    def get(self, request, *args, **kwargs):
        try:
            backup = review_backups.get_backup(self.review, request.user, kwargs["backup_id"])
        except DomainError:
            return redirect("review_backups", self.review.author.username, self.review.name)
        if files_are_local():
            return FileResponse(backup.file.open(), as_attachment=True, filename=backup.file.filename)
        return redirect(files_storage().url(backup.file.key))


class ReviewCodesView(LoginRequiredMixin, MainAuthorRequiredMixin, ReviewMixin, View):
    """
    The codes of the review: the prefixes it numbers its research questions, criteria, quality questions and data
    extraction fields with (RQ1, IC1, EC1, QA1, EX01 by default), and the codes typed by hand at the start of their
    names, which can be removed now that the review numbers them.
    """

    template_name = "settings/review_codes.html"

    def get(self, request, *args, **kwargs):
        prefixes = codes.prefixes(self.review)
        kinds = dict(codes.KINDS)
        context = {
            "review": self.review,
            "kinds": [
                {"key": key, "label": label, "prefix": prefixes[key], "default": codes.DEFAULT_PREFIXES[key]}
                for key, label in codes.KINDS
            ],
            "written": [
                dict(row, label={"criteria": "Selection criteria"}.get(row["kind"], kinds.get(row["kind"])))
                for row in codes.written(self.review)
            ],
        }
        return render(request, self.template_name, context)

    def post(self, request, *args, **kwargs):
        try:
            if request.POST.get("action") == "strip":
                changed = codes.strip_written(
                    review=self.review, keys=request.POST.getlist("keys"), actor=request.user
                )
                messages.success(
                    request, gettext("The codes were removed from %(count)s names.") % {"count": len(changed)}
                )
            else:
                prefixes = {key: request.POST.get(f"prefix-{key}", "") for key, _label in codes.KINDS}
                review_services.update_review(review=self.review, code_prefixes=prefixes)
                messages.success(request, gettext("The prefixes were saved."))
        except DomainError as error:
            messages.error(request, str(error))
        return redirect("review_codes", self.review.author.username, self.review.name)
