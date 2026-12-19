from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0004_remove_usersession_user_sessio_user_id_5efccf_idx_and_more"),
    ]

    operations = [
        migrations.RunSQL(
            sql=[
                "DROP TABLE IF EXISTS django_admin_log CASCADE",
                "DROP TABLE IF EXISTS django_session CASCADE",
            ],
            reverse_sql=None,
        ),
    ]
