from collections import Counter
from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import roles
from .forms import DecisionForm, IngestForm, ReviewAccessForm, SignUpForm
from .models import (
    AccessRequest, AuditLog, Cargo, DataSource, Recommendation, RiskForecast, Terminal, TruckAppointment, Vessel,
)
from .services import access, forecasting, ingestion, kpis, quality
from .services.audit import record as audit_record
from .services.recommendations import DecisionError, decide


def _terminal(request):
    """The pilot runs on one terminal; allow ?terminal=CODE if more are configured."""
    terminals = Terminal.objects.all()
    code = request.GET.get("terminal") or request.session.get("terminal")
    terminal = terminals.filter(code=code).first() if code else None
    terminal = terminal or terminals.first()
    if terminal:
        request.session["terminal"] = terminal.code
    return terminal, terminals


def _no_terminal(request):
    return render(request, "operations/empty.html")


def _paginate(request, qs, per_page=50):
    return Paginator(qs, per_page).get_page(request.GET.get("page"))


def home(request):
    """Landing page for visitors; signed-in users go straight to the dashboard."""
    if request.user.is_authenticated and not request.public_demo:
        return redirect("operations:dashboard")
    return render(request, "operations/landing.html", {"public_demo": request.public_demo})


@login_required
def dashboard(request):
    terminal, terminals = _terminal(request)
    if terminal is None:
        return _no_terminal(request)
    now = timezone.now()
    status = terminal.latest_status()
    forecasts = forecasting.latest_forecasts(terminal, now)
    dq = quality.assess(terminal, now)

    cargo = Cargo.objects.filter(terminal=terminal).exclude(readiness=Cargo.Readiness.EXITED)
    readiness = Counter(cargo.values_list("readiness", flat=True))
    clearance = Counter(cargo.values_list("clearance", flat=True))
    collectable = cargo.filter(readiness=Cargo.Readiness.READY, clearance=Cargo.Clearance.RELEASED).count()

    upcoming_appts = TruckAppointment.objects.filter(
        terminal=terminal, window_start__gte=now - timedelta(hours=4), window_start__lt=now + timedelta(hours=24),
        status__in=TruckAppointment.ACTIVE_STATUSES,
    ).select_related("cargo")
    early_trucks = [a for a in upcoming_appts if a.cargo_id and not a.cargo.is_collectable]

    vessels = Vessel.objects.filter(terminal=terminal).filter(
        Q(eta__gte=now - timedelta(hours=12), eta__lte=now + timedelta(hours=72))
        | Q(status__in=[Vessel.Status.AT_BERTH, Vessel.Status.WORKING])
    ).select_related("source")

    alerts = [f for f in forecasts if f.risk_level in (RiskForecast.Level.HIGH, RiskForecast.Level.CRITICAL)]
    max_util = max((f.utilisation for f in forecasts), default=1)

    return render(request, "operations/dashboard.html", {
        "terminal": terminal,
        "terminals": terminals,
        "now": now,
        "status": status,
        "status_stale": status.is_stale(now) if status else True,
        "forecasts": forecasts,
        "forecast_generated_at": forecasts[0].generated_at if forecasts else None,
        "scale": max(max_util, 1.1),
        "alerts": alerts,
        "dq": dq,
        "readiness": [(label, readiness.get(value, 0)) for value, label in Cargo.Readiness.choices if value != "exited"],
        "clearance": [(label, clearance.get(value, 0)) for value, label in Cargo.Clearance.choices],
        "collectable": collectable,
        "cargo_total": cargo.count(),
        "early_trucks": early_trucks[:10],
        "early_trucks_count": len(early_trucks),
        "vessels": vessels[:10],
        "open_recs": Recommendation.objects.filter(terminal=terminal, status=Recommendation.Status.PENDING)
        .select_related("forecast")[:5],
    })


@require_POST
@roles.role_required(roles.CAN_RUN_FORECAST)
def run_forecast(request):
    terminal, _ = _terminal(request)
    if terminal is None:
        return _no_terminal(request)
    fcs = forecasting.run_forecast(terminal, user=request.user)
    recs = Recommendation.objects.filter(terminal=terminal, status=Recommendation.Status.PENDING).count()
    messages.success(request, f"Forecast refreshed for {len(fcs)} windows; {recs} recommendation(s) awaiting decision.")
    return redirect("operations:dashboard")


@login_required
def forecast_detail(request, pk):
    f = get_object_or_404(RiskForecast.objects.select_related("terminal"), pk=pk)
    appts = (
        TruckAppointment.objects.filter(terminal=f.terminal, window_start__gte=f.window_start, window_start__lt=f.window_end)
        .exclude(status=TruckAppointment.Status.CANCELLED)
        .select_related("cargo")
    )
    return render(request, "operations/forecast_detail.html", {
        "f": f, "appointments": appts, "recommendations": f.recommendations.all(),
    })


@login_required
def recommendation_list(request):
    terminal, _ = _terminal(request)
    if terminal is None:
        return _no_terminal(request)
    status = request.GET.get("status", "pending")
    qs = Recommendation.objects.filter(terminal=terminal).select_related("forecast", "decided_by")
    if status != "all":
        qs = qs.filter(status=status)
    qs = qs.order_by("forecast__window_start", "rank") if status == "pending" else qs.order_by("-decided_at", "-created_at")
    return render(request, "operations/recommendation_list.html", {
        "page": _paginate(request, qs, 25),
        "status": status,
        "statuses": [("pending", "Awaiting decision"), ("accepted", "Accepted"), ("edited", "Edited"),
                     ("rejected", "Rejected"), ("superseded", "Superseded"), ("all", "All")],
    })


@login_required
def recommendation_detail(request, pk):
    rec = get_object_or_404(Recommendation.objects.select_related("forecast", "terminal", "decided_by"), pk=pk)
    can_decide = roles.has_role(request.user, roles.CAN_DECIDE)
    form = None
    if rec.is_open and can_decide:
        form = DecisionForm(request.POST or None, recommendation=rec)
        if request.method == "POST" and form.is_valid():
            selected = form.cleaned_data.get("changes") if "changes" in form.fields else None
            try:
                rec = decide(rec, request.user, form.cleaned_data["decision"], form.cleaned_data["reason"], selected)
            except DecisionError as exc:
                messages.error(request, str(exc))
            else:
                messages.success(request, f"Decision recorded: {rec.get_status_display()}.")
                return redirect("operations:recommendation_detail", pk=rec.pk)
    elif request.method == "POST":
        messages.error(request, "You cannot decide on this recommendation.")
    return render(request, "operations/recommendation_detail.html", {"rec": rec, "form": form})


@login_required
def vessel_list(request):
    terminal, _ = _terminal(request)
    if terminal is None:
        return _no_terminal(request)
    now = timezone.now()
    qs = Vessel.objects.filter(terminal=terminal).select_related("source")
    status = request.GET.get("status")
    if status:
        qs = qs.filter(status=status)
    page = _paginate(request, qs)
    for v in page:
        v.stale = v.status != Vessel.Status.DEPARTED and v.is_stale(now)
    return render(request, "operations/vessel_list.html", {"page": page, "status": status, "statuses": Vessel.Status.choices})


@login_required
def cargo_list(request):
    terminal, _ = _terminal(request)
    if terminal is None:
        return _no_terminal(request)
    now = timezone.now()
    qs = Cargo.objects.filter(terminal=terminal).select_related("vessel", "source")
    q = request.GET.get("q", "").strip()
    readiness = request.GET.get("readiness")
    clearance = request.GET.get("clearance")
    if q:
        qs = qs.filter(Q(container_id__icontains=q) | Q(consignee__icontains=q))
    if readiness:
        qs = qs.filter(readiness=readiness)
    if clearance:
        qs = qs.filter(clearance=clearance)
    page = _paginate(request, qs)
    for c in page:
        c.stale = c.readiness != Cargo.Readiness.EXITED and c.is_stale(now)
    return render(request, "operations/cargo_list.html", {
        "page": page, "q": q, "readiness": readiness, "clearance": clearance,
        "readiness_choices": Cargo.Readiness.choices, "clearance_choices": Cargo.Clearance.choices,
    })


@login_required
def appointment_list(request):
    terminal, _ = _terminal(request)
    if terminal is None:
        return _no_terminal(request)
    now = timezone.now()
    when = request.GET.get("when", "upcoming")
    status = request.GET.get("status")
    qs = TruckAppointment.objects.filter(terminal=terminal).select_related("cargo")
    if when == "upcoming":
        qs = qs.filter(window_end__gte=now)
    elif when == "past":
        qs = qs.filter(window_end__lt=now).order_by("-window_start")
    if status:
        qs = qs.filter(status=status)
    q = request.GET.get("q", "").strip()
    if q:
        qs = qs.filter(Q(reference__icontains=q) | Q(truck_plate__icontains=q) | Q(cargo__container_id__icontains=q)
                       | Q(haulier__icontains=q))
    return render(request, "operations/appointment_list.html", {
        "page": _paginate(request, qs), "when": when, "status": status, "q": q,
        "statuses": TruckAppointment.Status.choices,
    })


@login_required
def kpi_view(request):
    terminal, _ = _terminal(request)
    if terminal is None:
        return _no_terminal(request)
    pilot_start = kpis.resolve_pilot_start(request.GET.get("pilot_start"))
    report = kpis.kpi_report(terminal, pilot_start=pilot_start)
    return render(request, "operations/kpis.html", {"terminal": terminal, "report": report,
                                                    "pilot_start_value": request.GET.get("pilot_start", "")})


@login_required
def data_quality_view(request):
    terminal, _ = _terminal(request)
    if terminal is None:
        return _no_terminal(request)
    dq = quality.assess(terminal)
    kind = request.GET.get("kind")
    issues = [i for i in dq["issues"] if not kind or i.kind == kind]
    return render(request, "operations/data_quality.html", {
        "dq": dq, "issues": issues[:500], "issue_total": len(issues), "kind": kind,
        "sources": DataSource.objects.all().order_by("name"),
    })


@login_required
def ingest(request):
    form = IngestForm(request.POST or None, request.FILES or None, user=request.user)
    if not form.fields["dataset"].choices:
        messages.error(request, "Your role does not allow data uploads.")
        return redirect("operations:dashboard")
    result = None
    if request.method == "POST" and form.is_valid():
        dataset = form.cleaned_data["dataset"]
        if not roles.has_role(request.user, roles.INGEST_PERMISSIONS[dataset]):
            messages.error(request, "Your role does not allow uploads to that dataset.")
        else:
            result = ingestion.import_csv(dataset, form.cleaned_data["file"], form.cleaned_data["source"], request.user)
            if result.ok:
                messages.success(request, f"Imported: {result.created} created, {result.updated} updated.")
            else:
                messages.error(request, f"Nothing imported: {len(result.errors)} problem(s) found.")
    templates = [(key, spec["label"], ingestion.template_header(key))
                 for key, spec in ingestion.DATASETS.items()
                 if key in dict(form.fields["dataset"].choices)]
    return render(request, "operations/ingest.html", {"form": form, "result": result, "templates": templates})


@login_required
def ingest_template(request, dataset):
    if dataset not in ingestion.DATASETS:
        return redirect("operations:ingest")
    response = HttpResponse(ingestion.template_header(dataset) + "\n", content_type="text/csv")
    response["Content-Disposition"] = f'attachment; filename="{dataset}_template.csv"'
    return response


@roles.role_required(roles.CAN_VIEW_AUDIT)
def audit_log(request):
    qs = AuditLog.objects.select_related("user")
    action = request.GET.get("action", "").strip()
    if action:
        qs = qs.filter(action__startswith=action)
    return render(request, "operations/audit_log.html", {"page": _paginate(request, qs), "action": action})


@login_required
def about(request):
    return render(request, "operations/about.html", {"role_descriptions": roles.ROLE_DESCRIPTIONS})


def signup(request):
    if request.user.is_authenticated and not getattr(request, "public_demo", False):
        return redirect("operations:dashboard")
    form = SignUpForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        req = user.access_request
        audit_record("access.requested", obj=req, username=user.username,
                     requested_role=req.requested_role, organisation=req.organisation)
        return redirect("signup_done")
    return render(request, "registration/signup.html", {"form": form, "role_descriptions": roles.ROLE_DESCRIPTIONS})


def signup_done(request):
    return render(request, "registration/signup_done.html")


@roles.role_required(roles.CAN_APPROVE_ACCESS)
def access_request_list(request):
    status = request.GET.get("status", "pending")
    qs = AccessRequest.objects.select_related("user", "reviewed_by")
    if status != "all":
        qs = qs.filter(status=status)
    return render(request, "operations/access_request_list.html", {
        "page": _paginate(request, qs, 25), "status": status,
        "statuses": [("pending", "Awaiting approval"), ("approved", "Approved"), ("rejected", "Rejected"), ("all", "All")],
    })


@roles.role_required(roles.CAN_APPROVE_ACCESS)
def access_request_review(request, pk):
    req = get_object_or_404(AccessRequest.objects.select_related("user", "reviewed_by"), pk=pk)
    form = None
    if req.status == AccessRequest.Status.PENDING:
        form = ReviewAccessForm(request.POST or None, reviewer=request.user, access_request=req)
        if request.method == "POST" and form.is_valid():
            try:
                req = access.review(req, request.user, form.cleaned_data["decision"],
                                    form.cleaned_data["role"], form.cleaned_data["note"])
            except access.AccessError as exc:
                messages.error(request, str(exc))
            else:
                granted = f" as {req.granted_role}" if req.granted_role else ""
                messages.success(request, f"{req.user.username}: {req.get_status_display().lower()}{granted}.")
                return redirect("operations:access_request_list")
    return render(request, "operations/access_request_review.html", {
        "req": req, "form": form, "requested_role_desc": roles.ROLE_DESCRIPTIONS.get(req.requested_role, ""),
    })
