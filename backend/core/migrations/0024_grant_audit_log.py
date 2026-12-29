"""Право «Смотреть журнал действий сотрудников» — ролям, которые настраивают роли (руководитель)."""

from django.contrib.auth.management import create_permissions
from django.db import migrations


def grant(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    Permission = apps.get_model("auth", "Permission")
    core_config = apps.get_app_config("core")
    core_config.models_module = True
    create_permissions(core_config, apps=apps, verbosity=0)
    permission = Permission.objects.filter(
        content_type__app_label="core", codename="view_audit_log"
    ).first()
    if permission is None:
        return
    for group in Group.objects.filter(
        permissions__content_type__app_label="auth", permissions__codename="change_group"
    ).distinct():
        group.permissions.add(permission)


class Migration(migrations.Migration):
    dependencies = [("core", "0023_audit_log_permission")]
    operations = [migrations.RunPython(grant, migrations.RunPython.noop)]
