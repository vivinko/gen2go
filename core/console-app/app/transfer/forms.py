import datetime

from django import forms
from django.utils import timezone


class ExportForm(forms.Form):
    include_members = forms.BooleanField(
        required=False, initial=True, label='グループのメンバーも含める',
        help_text='オフにすると、グループのオーナーだけを出力します。',
    )
    include_password_hashes = forms.BooleanField(
        required=False, initial=False, label='メンバーのパスワードを引き継ぐ',
        help_text='オンにすると、パスワードのハッシュ値をファイルに含めます。移行先で同じパスワードで'
                  'ログインできますが、ファイルが漏れると総当たりで解読される危険があります。'
                  'オフの場合、移行先でパスワードを設定し直します。',
    )
    include_vectors = forms.BooleanField(
        required=False, initial=True, label='ナレッジストアのベクトルを含める',
        help_text='オフにすると、移行先で元のファイルから作り直します（埋め込みAPIの費用がかかります）。',
    )
    include_logs = forms.BooleanField(
        required=False, initial=True, label='ログを含める',
        help_text='生成ログ・会話履歴・チャット分析の日次集計を出力します。',
    )
    logs_since = forms.DateField(
        required=False, label='ログの開始日',
        help_text='指定すると、この日以降のログだけを出力します（会話履歴は期間によらずすべて出力します）。',
        widget=forms.DateInput(attrs={'type': 'date'}),
    )

    def clean(self):
        data = super().clean()
        if not data.get('include_members'):
            # オーナー本人は移行先でログイン中のユーザーに対応づけるので、ハッシュは使わない
            data['include_password_hashes'] = False
        return data

    def to_options(self) -> dict:
        data = self.cleaned_data
        since = None
        if data.get('include_logs') and data.get('logs_since'):
            start = datetime.datetime.combine(data['logs_since'], datetime.time.min)
            since = timezone.make_aware(start).isoformat()
        return {
            'include_members': bool(data.get('include_members')),
            'include_password_hashes': bool(data.get('include_password_hashes')),
            'include_vectors': bool(data.get('include_vectors')),
            'include_logs': bool(data.get('include_logs')),
            'logs_since': since,
        }
