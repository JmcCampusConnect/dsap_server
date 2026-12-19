from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("departments", "0002_normalize_academic_department_status"),
    ]

    operations = [
        migrations.RemoveField(
            model_name="servicedepartment",
            name="hod_user_id",
        ),
    ]
