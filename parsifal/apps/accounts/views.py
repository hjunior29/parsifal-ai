from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.messages.views import SuccessMessageMixin
from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse_lazy
from django.utils.translation import gettext, gettext_lazy as _
from django.views import View
from django.views.generic import RedirectView, UpdateView

from parsifal.apps.accounts import agents as agent_services, services
from parsifal.apps.accounts.forms import ApiKeyForm, JevIntegrationForm, ProfileForm, UserEmailForm, model_label
from parsifal.apps.core import jev, library_proxy
from parsifal.apps.core.exceptions import DomainError


class SettingsRedirectView(LoginRequiredMixin, RedirectView):
    pattern_name = "settings:profile"


class UpdateProfileView(LoginRequiredMixin, SuccessMessageMixin, UpdateView):
    form_class = ProfileForm
    success_url = reverse_lazy("settings:profile")
    success_message = _("Your profile was updated with success!")
    template_name = "accounts/profile.html"

    def get_object(self, queryset=None):
        return self.request.user.profile


class UpdateEmailsView(LoginRequiredMixin, SuccessMessageMixin, UpdateView):
    form_class = UserEmailForm
    success_url = reverse_lazy("settings:emails")
    success_message = _("Account email was updated with success!")
    template_name = "accounts/emails.html"

    def get_object(self, queryset=None):
        return self.request.user


class ApiTokenListView(LoginRequiredMixin, View):
    """
    Settings → API keys: the user's keys and agents. A key acts as the user ("myself") or belongs to an agent, an
    account of its own working on all the user's reviews in the user's name. Only here, in the browser, are keys
    and agents created and managed: a key cannot do it. The raw key is rendered once, right after creation.
    """

    template_name = "accounts/tokens.html"

    def _render(self, form=None, created=None):
        owner = self.request.user
        agents = agent_services.list_agents(owner)
        rows = []
        for agent in agents:
            stats = agent_services.stats(agent)
            rows.append({"agent": agent, "stats": stats, "keys": list(agent.user.api_tokens.all())})
        context = {
            "form": form or ApiKeyForm(agents=agents),
            "tokens": owner.api_tokens.all(),
            "agents": rows,
            "created": created,
            "deletion_warning": agent_services.DELETION_WARNING,
        }
        return render(self.request, self.template_name, context)

    def get(self, request):
        return self._render()

    def post(self, request):
        agents = agent_services.list_agents(request.user)
        form = ApiKeyForm(request.POST, agents=agents)
        if not form.is_valid():
            return self._render(form=form)
        holder = form.cleaned_data["holder"]
        try:
            created = agent_services.create_key(
                request.user,
                name=form.cleaned_data["name"],
                agent_name=form.cleaned_data["agent_name"] if holder == ApiKeyForm.NEW_AGENT else None,
                agent_id=None if holder in (ApiKeyForm.NEW_AGENT, ApiKeyForm.MYSELF) else holder,
            )
        except DomainError as error:
            messages.error(request, str(error))
            return self._render(form=form)
        messages.success(request, _("Key created. Copy it now: it will not be shown again."))
        # Rendered, not redirected: the key is shown exactly once and never stored.
        return self._render(created=created)


def _own_key(user, token_id):
    """One of the keys of ``user`` or of its agents; 404 for anyone else's."""
    try:
        return agent_services.get_key(user, token_id)
    except DomainError:
        raise Http404


class ApiTokenRevokeView(LoginRequiredMixin, View):
    def post(self, request, token_id):
        token = _own_key(request.user, token_id)
        token.revoke()
        messages.success(request, _("Key %(name)s was revoked.") % {"name": token.name})
        return redirect("settings:tokens")


class ApiTokenDeleteView(LoginRequiredMixin, View):
    """Delete a key for good; only a revoked key can be deleted."""

    def post(self, request, token_id):
        token = _own_key(request.user, token_id)
        if token.is_active:
            messages.error(request, _("Revoke the key %(name)s before deleting it.") % {"name": token.name})
        else:
            token.delete()
            messages.success(request, _("Key %(name)s was deleted.") % {"name": token.name})
        return redirect("settings:tokens")


class AgentActionView(LoginRequiredMixin, View):
    """Deactivate (keys revoked, what it recorded kept), activate again, or delete one of the user's agents."""

    def post(self, request, agent_id):
        action = request.POST.get("action")
        try:
            if action == "deactivate":
                agent = agent_services.deactivate(request.user, agent_id)
                messages.success(
                    request, _("Agent %(name)s was deactivated: its keys were revoked.") % {"name": agent.name}
                )
            elif action == "activate":
                agent = agent_services.activate(request.user, agent_id)
                messages.success(
                    request,
                    _("Agent %(name)s is active again. Give it a new key to use it.") % {"name": agent.name},
                )
            elif action == "delete":
                name = agent_services.get_agent(request.user, agent_id).name
                agent_services.delete_agent(request.user, agent_id)
                messages.success(
                    request, _("Agent %(name)s and everything it recorded were deleted.") % {"name": name}
                )
            else:
                messages.error(request, _("Unknown action."))
        except DomainError as error:
            messages.error(request, str(error))
        return redirect("settings:tokens")


class IntegrationModelsView(LoginRequiredMixin, View):
    """Jev's models for the key being typed (or the saved one), so the page fills the select before saving."""

    def post(self, request):
        try:
            models = services.test_jev(request.user, api_key=request.POST.get("api_key"))
        except DomainError as error:
            return JsonResponse({"error": str(error)}, status=400)
        return JsonResponse({"models": [{"name": m["name"], "label": model_label(m)} for m in models]})


class IntegrationsView(LoginRequiredMixin, View):
    """
    Third-party services the user connected. Jev: save or replace the API key and the model, check that the key
    works, or remove it. The saved key is never rendered back, only its last characters.
    """

    template_name = "accounts/integrations.html"

    def _models(self, integration, api_key=None):
        """Jev's model list, asked on every page load: with the key being saved, else the saved one."""
        if api_key or integration:
            return services.jev_models(self.request.user, api_key=api_key)
        return [], ""

    def _render(self, form=None, models=None, models_error=""):
        integration = services.get_jev(self.request.user)
        if form is None:
            models, models_error = self._models(integration)
            form = JevIntegrationForm(
                initial={"model": integration.model if integration else jev.DEFAULT_MODEL},
                has_key=integration is not None,
                models=models,
                current_model=integration.model if integration else None,
                models_error=models_error,
            )
        context = {"jev": integration, "form": form, "models_error": models_error}
        return render(self.request, self.template_name, context)

    def get(self, request):
        return self._render()

    def post(self, request):
        action = request.POST.get("action")
        if action == "remove":
            if services.remove_jev(request.user):
                messages.success(request, gettext("The Jev API key was removed."))
            return redirect("settings:integrations")
        if action == "test":
            try:
                models = services.test_jev(request.user)
            except DomainError as error:
                messages.error(request, str(error))
            else:
                available = ", ".join(model["name"] for model in models) or gettext("none listed")
                messages.success(
                    request, gettext("Jev accepted the key. Models available: %(models)s.") % {"models": available}
                )
            return redirect("settings:integrations")
        integration = services.get_jev(request.user)
        models, models_error = self._models(integration, api_key=request.POST.get("api_key", "").strip() or None)
        form = JevIntegrationForm(
            request.POST,
            has_key=integration is not None,
            models=models,
            current_model=integration.model if integration else None,
            models_error=models_error,
        )
        if not form.is_valid():
            return self._render(form, models, models_error)
        services.save_jev(request.user, api_key=form.cleaned_data["api_key"], model=form.cleaned_data["model"])
        messages.success(request, gettext("Jev settings saved."))
        return redirect("settings:integrations")


class LibraryAccessView(LoginRequiredMixin, View):
    """
    The user's library proxy (CAPES access through CAFe, or another library's EZproxy): save it from the address of
    a page opened through it, or remove it. The study window then has a Via CAPES link (``Article.access_url``).
    """

    template_name = "accounts/library_access.html"

    def _render(self, address="", error=""):
        access = services.get_library_access(self.request.user)
        context = {
            "access": access,
            "label": library_proxy.label(access.proxy) if access else "Via CAPES",
            "address": address,
            "error": error,
        }
        return render(self.request, self.template_name, context)

    def get(self, request):
        return self._render()

    def post(self, request):
        if request.POST.get("action") == "remove":
            if services.remove_library_access(request.user):
                messages.success(request, gettext("The library access was removed."))
            return redirect("settings:library_access")
        address = request.POST.get("address", "")
        try:
            access = services.save_library_access(request.user, address=address)
        except DomainError as error:
            return self._render(address=address, error=str(error))
        messages.success(
            request,
            gettext("Saved. Studies now open through %(proxy)s with %(label)s in the study window.")
            % {"proxy": access.proxy, "label": library_proxy.label(access.proxy)},
        )
        return redirect("settings:library_access")
