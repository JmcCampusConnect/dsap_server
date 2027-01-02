from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("notifications", "0018_inappnotification"),
    ]

    operations = [
        migrations.AlterModelTable(
            name="inappnotification",
            table="notification_log",
        ),
    ]
