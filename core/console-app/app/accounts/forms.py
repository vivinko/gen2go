from django import forms
from django.conf import settings
from allauth.account.forms import LoginForm, SignupForm, ResetPasswordForm, ResetPasswordKeyForm, ChangePasswordForm

class CustomLoginForm(LoginForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['login'].widget.attrs.update({
            'type': 'login',
            'class': 'form-control form-control-user',
            'id': 'inputLogin',
            'placeholder': 'メールアドレスを入力...',
        })
        self.fields['password'].widget.attrs.update({
            'type': 'login',
            'class': 'form-control form-control-user',
            'id': 'inputPassword',
            'placeholder': 'パスワードを入力...',
        })
        # Remember-me checkbox styling (shown when ACCOUNT_SESSION_REMEMBER = None)
        if 'remember' in self.fields:
            self.fields['remember'].widget.attrs.update({
                'class': 'form-check-input',
                'id': 'checkRememberPassword',
            })
    def clean_email(self):
        data = self.cleaned_data['email']
        return super().clean_email()

class CustomSignupForm(SignupForm):
    first_name = forms.CharField(max_length=30, label='名')
    last_name = forms.CharField(max_length=30, label='姓')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # reCAPTCHAは鍵が設定されているときだけ使う（redplum/settings.py: RECAPTCHA_ENABLED）。
        # 未設定のときはdjango_recaptchaがINSTALLED_APPSに入らないため、importもここで行う。
        if settings.RECAPTCHA_ENABLED:
            from django_recaptcha.fields import ReCaptchaField
            from django_recaptcha.widgets import ReCaptchaV3
            self.fields['captcha'] = ReCaptchaField(widget=ReCaptchaV3)
        for field_name, field in self.fields.items():
            if field_name not in ['captcha']:
                field.widget.attrs.update({
                    'type': 'login',
                    'class': 'form-control form-control-user',
                })
        self.fields['first_name'].widget.attrs.update({
            'placeholder': '名'
        })
        self.fields['last_name'].widget.attrs.update({
            'placeholder': '姓'
        })

    def clean_email(self):
        data = self.cleaned_data['email']
        return super().clean_email()

    def save(self, request):
        user = super(CustomSignupForm, self).save(request)
        user.first_name = self.cleaned_data['first_name']
        user.last_name = self.cleaned_data['last_name']
        user.save()
        return user

class CustomResetPasswordForm(ResetPasswordForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for key in self.fields.keys():
            self.fields[key].widget.attrs.update({
                'class': 'form-control form-control-user',
            })

class CustomResetPasswordKeyForm(ResetPasswordKeyForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for key in self.fields.keys():
            self.fields[key].widget.attrs.update({
                'class': 'form-control form-control-user',
            })

class CustomChangePasswordForm(ChangePasswordForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for key in self.fields.keys():
            self.fields[key].widget.attrs.update({
                'class': 'form-control form-control-user',
            })
