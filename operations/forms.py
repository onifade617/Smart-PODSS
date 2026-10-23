from django import forms
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm
from django.contrib.auth.models import User

from . import roles
from .models import AccessRequest, DataSource
from .services.ingestion import DATASETS


class DecisionForm(forms.Form):
    decision = forms.ChoiceField(
        choices=[("accept", "Accept"), ("reject", "Reject")], widget=forms.RadioSelect, initial="accept"
    )
    changes = forms.MultipleChoiceField(
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text="Untick any change you do not want applied (this records the decision as 'accepted with edits').",
    )
    reason = forms.CharField(
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text="Required. Explain why you accepted, edited or rejected this recommendation.",
    )

    def __init__(self, *args, recommendation, **kwargs):
        super().__init__(*args, **kwargs)
        choices = [(str(c["appointment_id"]), c["reference"]) for c in recommendation.proposed_changes]
        self.fields["changes"].choices = choices
        self.fields["changes"].initial = [c for c, _ in choices]
        if not choices:
            del self.fields["changes"]


class IngestForm(forms.Form):
    dataset = forms.ChoiceField()
    source = forms.ModelChoiceField(queryset=DataSource.objects.filter(access_authorized=True))
    file = forms.FileField(help_text="UTF-8 CSV, max 5 MB.")

    MAX_BYTES = 5 * 1024 * 1024

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        user_roles = roles.user_roles(user)
        self.fields["dataset"].choices = [
            (key, spec["label"]) for key, spec in DATASETS.items() if user_roles & roles.INGEST_PERMISSIONS[key]
        ]

    def clean_file(self):
        f = self.cleaned_data["file"]
        if f.size > self.MAX_BYTES:
            raise forms.ValidationError("File is larger than 5 MB.")
        if not f.name.lower().endswith(".csv"):
            raise forms.ValidationError("Upload a .csv file.")
        return f


class SignUpForm(UserCreationForm):
    """Request an account. The account stays inactive until approved."""

    first_name = forms.CharField(max_length=150)
    last_name = forms.CharField(max_length=150)
    email = forms.EmailField(help_text="Use your work email address.")
    organisation = forms.CharField(max_length=150, help_text="e.g. terminal operator, haulage company, shipping agency.")
    job_title = forms.CharField(max_length=120, required=False)
    phone = forms.CharField(max_length=30, required=False)
    requested_role = forms.ChoiceField(
        choices=[(r, r) for r in roles.ALL_ROLES],
        widget=forms.RadioSelect,
        help_text="Pick the role that matches your job. An administrator confirms it.",
    )
    justification = forms.CharField(
        label="Why do you need access?",
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text="Say what you will use PODSS for. This helps the administrator approve you quickly.",
    )

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("username", "first_name", "last_name", "email")

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("An account or request with this email already exists.")
        return email

    def save(self, commit=True):
        user = super().save(commit=False)
        user.email = self.cleaned_data["email"]
        user.is_active = False  # cannot sign in until approved
        if commit:
            user.save()
            AccessRequest.objects.create(
                user=user,
                organisation=self.cleaned_data["organisation"],
                job_title=self.cleaned_data["job_title"],
                phone=self.cleaned_data["phone"],
                requested_role=self.cleaned_data["requested_role"],
                justification=self.cleaned_data["justification"],
            )
        return user


class ReviewAccessForm(forms.Form):
    decision = forms.ChoiceField(choices=[("approve", "Approve"), ("reject", "Reject")], widget=forms.RadioSelect,
                                 initial="approve")
    role = forms.ChoiceField(help_text="Role to grant. You can change it from what was requested.")
    note = forms.CharField(widget=forms.Textarea(attrs={"rows": 2}), required=False,
                           help_text="Required when rejecting. Recorded in the audit trail.")

    def __init__(self, *args, reviewer, access_request, **kwargs):
        super().__init__(*args, **kwargs)
        grantable = roles.grantable_roles(reviewer)
        self.fields["role"].choices = [(r, r) for r in grantable]
        if access_request.requested_role in grantable:
            self.fields["role"].initial = access_request.requested_role

    def clean(self):
        data = super().clean()
        if data.get("decision") == "reject" and not (data.get("note") or "").strip():
            self.add_error("note", "Give a reason for rejecting this request.")
        return data


class PodssAuthenticationForm(AuthenticationForm):
    """Tells people with a correct password that their request is still awaiting approval."""

    def clean(self):
        try:
            return super().clean()
        except forms.ValidationError:
            username = self.cleaned_data.get("username")
            password = self.cleaned_data.get("password")
            user = User.objects.filter(username=username, is_active=False).first() if username else None
            if user and password and user.check_password(password):
                req = getattr(user, "access_request", None)
                if req and req.status == AccessRequest.Status.PENDING:
                    raise forms.ValidationError(
                        "Your access request is awaiting approval by a Data Administrator.", code="pending")
                raise forms.ValidationError("This account is not active. Contact your Data Administrator.",
                                            code="inactive")
            raise
