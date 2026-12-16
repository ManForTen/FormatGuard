from django import forms


class UploadForm(forms.Form):
    file = forms.FileField(allow_empty_file=True)
    declared_format = forms.ChoiceField(choices=[(x, x) for x in ("JSON", "XML", "CSV", "TXT")])


class EventFilters(forms.Form):
    result = forms.ChoiceField(required=False, choices=[("", "Все")] + [(x, x) for x in ("MATCH", "BLOCK", "VALID", "INVALID", "STORED", "INFO")])
    format = forms.ChoiceField(required=False, choices=[("", "Все")] + [(x, x) for x in ("JSON", "XML", "CSV", "TXT")])
    object_id = forms.UUIDField(required=False)
    start = forms.DateTimeField(required=False)
    end = forms.DateTimeField(required=False)
    after = forms.IntegerField(required=False, min_value=0, initial=0)

    def clean(self):
        values = super().clean()
        if values.get("start") and values.get("end") and values["start"] > values["end"]:
            raise forms.ValidationError("Начало периода должно предшествовать окончанию.")
        return values
