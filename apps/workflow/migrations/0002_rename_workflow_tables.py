from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("workflow", "0001_initial"),
    ]

    operations = [
        migrations.AlterModelTable(
            name="workflowstep",
            table="service_workflow_step",
        ),
        migrations.AlterModelTable(
            name="workflowhistory",
            table="request_workflow_history",
        ),
    ]
