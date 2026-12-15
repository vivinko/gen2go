from django import forms
from django.forms.models import BaseInlineFormSet
from accounts.utils import *
from console.models import *
from console.widgets import *
from console.forms import CharFieldBoolean
from console.consts import *

class UserInlineFormSet(BaseInlineFormSet):
    def __init__(self, *args, **kwargs):
        self.user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs)

    def _construct_form(self, i, **kwargs):
        kwargs['user'] = self.user
        return super()._construct_form(i, **kwargs)


class UserConfigForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        self.user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs)
        item = USER_CONFIG_ITEMS.get(self.instance.config_key)
        if item['type'] == 'checkbox':
            self.fields['config_value'] = CharFieldBoolean(widget=FormCheckInputWidget(attrs={}, label=item['label']))
        elif item['type'] == 'select':
            choices = []
            if item['choices'] == 'my_groups':
                object_list = self.user.groups.all()
                for group in object_list:
                    choices.append((str(group.pk), get_group_name(group)))
            self.fields['config_value'].widget = FormSelectWidget(attrs={}, label=item['label'], choices=choices)
        elif item['type'] == 'number':
            self.fields['config_value'].widget = FormNumberInputWidget(attrs={}, label=item['label'])
        else:
            self.fields['config_value'].widget = FormTextInputWidget(attrs={}, label=item['label'])
    
    class Meta:
        model = UserConfig
        fields = ('config_key', 'config_value')
