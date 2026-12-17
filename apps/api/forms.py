from django import forms


class APIKeyForm(forms.Form):
    """Name a key so it can be identified and revoked later."""

    name = forms.CharField(
        max_length=100,
        required=True,
        label="Key name",
        help_text='Where this key is used, e.g. "CRM" or "CI".',
        widget=forms.TextInput(
            attrs={
                "class": "w-full rounded-lg border-slate-300 text-sm",
                "placeholder": "CRM",
                "maxlength": "100",
            }
        ),
    )
