from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("documents", "0002_initial"),
    ]

    operations = [
        migrations.AlterModelTable(
            name="document",
            table="request_document",
        ),
    ]
