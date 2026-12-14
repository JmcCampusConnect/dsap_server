# Phase 1 of email redesign: unlimited templates with per-key status messages.
# (Hand-written because a pre-existing import crash in apps.workflow.constants
# blocked makemigrations until Phase 2.)

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('notifications', '0004_alter_notification_status'),
    ]

    operations = [
        migrations.AlterModelOptions(
            name='notificationtemplate',
            options={'ordering': ['name', 'id']},
        ),
        migrations.AlterUniqueTogether(
            name='notificationtemplate',
            unique_together=set(),
        ),
        migrations.AlterField(
            model_name='notificationtemplate',
            name='event_code',
            field=models.CharField(blank=True, default='', max_length=40, null=True),
        ),
        migrations.AddField(
            model_name='notificationtemplate',
            name='status_messages',
            field=models.JSONField(blank=True, default=dict),
        ),
    ]
