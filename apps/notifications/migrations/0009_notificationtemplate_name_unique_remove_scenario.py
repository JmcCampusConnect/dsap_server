from django.db import migrations, models


def make_template_names_unique(apps, schema_editor):
    template_model = apps.get_model("notifications", "NotificationTemplate")
    used_names = set()

    for template in template_model.objects.order_by("pk").iterator():
        base_name = (template.name or "").strip() or f"Notification Template {template.pk}"
        candidate = base_name[:150]
        suffix_number = 1

        while candidate.casefold() in used_names:
            suffix_number += 1
            suffix = f" ({template.pk}-{suffix_number})"
            candidate = f"{base_name[:150 - len(suffix)]}{suffix}"

        if template.name != candidate:
            template.name = candidate
            template.save(update_fields=["name"])
        used_names.add(candidate.casefold())


class Migration(migrations.Migration):

    dependencies = [
        ("notifications", "0008_notificationtemplate_is_active_and_more"),
    ]

    operations = [
        migrations.RunPython(make_template_names_unique, migrations.RunPython.noop),
        migrations.RemoveField(
            model_name="notificationtemplate",
            name="scenario",
        ),
        migrations.AlterField(
            model_name="notificationtemplate",
            name="name",
            field=models.CharField(max_length=150, unique=True),
        ),
    ]
