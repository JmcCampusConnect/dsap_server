from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0005_drop_unused_django_tables"),
        ("auth", "0012_alter_user_first_name_max_length"),
    ]

    operations = [
        migrations.RunSQL(
            sql=[
                "DROP TABLE IF EXISTS auth_group_permissions CASCADE",
                "DROP TABLE IF EXISTS auth_group CASCADE",
            ],
            reverse_sql=None,
        ),
    ]
