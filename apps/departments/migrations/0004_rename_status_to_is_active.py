from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("departments", "0003_remove_service_department_hod_user_id"),
    ]

    operations = [
        migrations.RenameField(
            model_name="servicedepartment",
            old_name="status",
            new_name="is_active",
        ),
    ]
