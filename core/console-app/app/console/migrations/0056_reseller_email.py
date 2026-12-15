from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('console', '0055_knowledgestore_alpha_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='reseller',
            name='email',
            field=models.EmailField(blank=True, max_length=254, null=True, verbose_name='メールアドレス'),
        ),
    ]

