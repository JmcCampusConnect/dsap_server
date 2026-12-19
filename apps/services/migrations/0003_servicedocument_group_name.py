from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("services", "0002_servicedocument_group_key_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="servicedocument",
            name="group_name",
            field=models.CharField(blank=True, max_length=150, null=True),
        ),
    ]
