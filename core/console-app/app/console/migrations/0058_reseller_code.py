from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('console', '0057_groupprofile_monthly_consumption_credits_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='reseller',
            name='code',
            field=models.CharField(blank=True, max_length=50, null=True, unique=True, verbose_name='リセラーコード'),
        ),
    ]
