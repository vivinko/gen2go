from typing import Any
from django.forms import Widget

class FormTextInputWidget(Widget):
    template_name = 'core/widget/form_text_input_widget.html'

    def __init__(self, attrs={}, label=''):
        super().__init__(attrs)
        self.label = label

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        context['for'] = context['widget']['attrs']['id']
        context['label'] = self.label
        return context

class FormNumberInputWidget(Widget):
    template_name = 'core/widget/form_number_input_widget.html'

    def __init__(self, attrs={}, label=''):
        super().__init__(attrs)
        self.label = label

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        context['for'] = context['widget']['attrs']['id']
        context['label'] = self.label
        return context

class FormCheckInputWidget(Widget):
    template_name = 'core/widget/form_check_input_widget.html'

    def __init__(self, attrs={}, label=''):
        super().__init__(attrs)
        self.label = label

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        context['widget']['attrs']['class'] = 'form-check-input'
        context['for'] = context['widget']['attrs']['id']
        context['label'] = self.label
        return context
    
class FormCheckInputRadioWidget(Widget):
    template_name = 'core/widget/form_check_input_radio_widget.html'

    def __init__(self, attrs={}, label='', choices=[]):
        super().__init__(attrs)
        self.label = label
        self.choices = choices

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        context['widget']['attrs']['class'] = 'form-check-input'
        context['for'] = context['widget']['attrs']['id']
        context['label'] = self.label
        context['choices'] = self.choices
        return context
    
class FormSelectWidget(Widget):
    template_name = 'core/widget/form_select_widget.html'

    def __init__(self, attrs={}, label='', choices=[]):
        super().__init__(attrs)
        self.label = label
        self.choices = choices

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        context['for'] = context['widget']['attrs']['id']
        context['label'] = self.label
        context['choices'] = self.choices
        return context

class BootstrapCheckWidget(Widget):
    template_name = 'core/widget/bootstrap_check_widget.html'

    def __init__(self, attrs={}, label='', tooltip=''):
        super().__init__(attrs)
        self.label = label
        self.tooltip = tooltip

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        if context['widget']['value'] == 'on':
            context['widget']['value'] = 'True'
        context['widget']['attrs']['class'] = 'form-check-input'
        context['for'] = context['widget']['attrs']['id']
        context['label'] = self.label
        context['tooltip'] = self.tooltip
        return context
