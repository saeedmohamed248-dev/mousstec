from django.db import migrations

GROUPS = ('agent_inbox_only', 'team_goals', 'team_trials')


def create_team_groups(apps, schema_editor):
    # المجموعة على schema المنصة بس — من غير أي صلاحيات Django (الصفحة بتتحقق من العضوية بنفسها)
    if getattr(schema_editor.connection, 'schema_name', 'public') != 'public':
        return
    Group = apps.get_model('auth', 'Group')
    for name in GROUPS:
        Group.objects.get_or_create(name=name)


class Migration(migrations.Migration):
    dependencies = [
        ('claude_connector', '0001_initial'),
        ('auth', '0012_alter_user_first_name_max_length'),
    ]

    operations = [migrations.RunPython(create_team_groups, migrations.RunPython.noop)]
