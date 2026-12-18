from django import forms


class ProjectForm(forms.Form):
    name = forms.CharField(max_length=120)
    description = forms.CharField(max_length=2000, required=False, widget=forms.Textarea(attrs={"rows": 2}))


class DeviceForm(forms.Form):
    project = forms.UUIDField()
    name = forms.CharField(max_length=120)
    description = forms.CharField(max_length=2000, required=False)
    mandatory = forms.BooleanField(required=False)


class GenerateForm(forms.Form):
    project = forms.UUIDField()
    device = forms.UUIDField()
    acquisition = forms.UUIDField()
    creation_key = forms.UUIDField()
    description = forms.CharField(max_length=2000, required=False)
