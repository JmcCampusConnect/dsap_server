from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("services", "0005_rename_status_to_is_active"),
    ]

    operations = [
        migrations.AlterModelTable(
            name="servicefield",
            table="service_form_field",
        ),
        migrations.AlterModelTable(
            name="servicefeecomponent",
            table="service_fee",
        ),
    ]
