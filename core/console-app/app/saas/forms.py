from django import forms
from console.models import *
from console.consts import *


class AdminGroupProfileForm(forms.ModelForm):
    reseller = forms.ModelChoiceField(
        queryset=Reseller.objects.none(),
        required=False,
        empty_label='（リセラー未設定）',
        label='リセラー',
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['prefecture'] = forms.ChoiceField(
            choices=PREFECTURES,
            label='都道府県',
            widget=forms.Select(attrs={'class': 'form-select'})
        )
        self.fields['reseller'].queryset = Reseller.objects.all().order_by('name')
        self.fields['reseller'].widget.attrs.update({'class': 'form-select'})
        self.fields['reseller'].label_from_instance = lambda obj: obj.name
        if 'charge_plan' in self.fields:
            self.fields['charge_plan'].label = '請求プラン'
            self.fields['charge_plan'].widget.attrs.update({'class': 'form-select'})
        for field_name, field in self.fields.items():
            if field_name not in ['prefecture', 'reseller', 'charge_plan']:
                field.widget.attrs.update({'class': 'form-control'})

    class Meta:
        model = GroupProfile
        fields = ('company_name', 'postal_code', 'prefecture', 'address_1', 'address_2', 'phone', 'reseller', 'charge_plan')
