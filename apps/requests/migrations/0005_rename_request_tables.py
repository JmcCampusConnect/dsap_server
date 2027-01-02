from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("requests", "0004_replace_coe_in_user_text"),
    ]

    operations = [
        migrations.AlterModelTable(
            name="requestfieldvalue",
            table="request_form_value",
        ),
        migrations.AlterModelTable(
            name="requestfeeline",
            table="request_fee",
        ),
    ]
