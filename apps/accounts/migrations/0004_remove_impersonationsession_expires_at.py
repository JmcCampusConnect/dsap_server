from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0003_impersonationsession'),
    ]

    operations = [
        migrations.RemoveField(
            model_name='impersonationsession',
            name='expires_at',
        ),
    ]
