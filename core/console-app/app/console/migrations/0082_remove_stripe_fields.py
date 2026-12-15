# Stripe決済の削除。
#
# GroupProfileのStripe専用の項目を削除する。請求プラン（charge_plan）は残し、
# 管理画面で切り替える。
# 逆方向のマイグレーションでは列が復元される（値は戻らない）。

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('console', '0081_remove_bedrock_model_class'),
    ]

    operations = [
        migrations.RemoveField(model_name='groupprofile', name='checkout_session_id'),
        migrations.RemoveField(model_name='groupprofile', name='customer'),
        migrations.RemoveField(model_name='groupprofile', name='subscription'),
        migrations.RemoveField(model_name='groupprofile', name='subscription_metered_item'),
    ]
