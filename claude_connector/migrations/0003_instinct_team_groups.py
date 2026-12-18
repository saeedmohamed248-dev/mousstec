from django.db import migrations

# 👥 سعيد عمل حساب «Instinct» بنفسه من الأدمن (من غير مجموعات) وطلب إننا نسهّلها:
# بنحطه في مجموعتين بس — صندوق الرسايل ولوحة الأهداف. مابنعملش مستخدم ولا بنلمس الباسورد،
# ولو الحساب staff أو superuser مابنلمسوش خالص.
USERNAME = 'instinct'
GROUPS = ('agent_inbox_only', 'team_goals')


def add_instinct_to_team(apps, schema_editor):
    if getattr(schema_editor.connection, 'schema_name', 'public') != 'public':
        return
    User = apps.get_model('auth', 'User')
    Group = apps.get_model('auth', 'Group')
    users = list(User.objects.filter(username__iexact=USERNAME, is_staff=False, is_superuser=False))
    if len(users) != 1:
        return  # مفيش حساب أو فيه أكتر من واحد بنفس الاسم ⇒ سعيد يختار بنفسه
    groups = [Group.objects.get_or_create(name=name)[0] for name in GROUPS]
    users[0].groups.add(*groups)


class Migration(migrations.Migration):
    dependencies = [
        ('claude_connector', '0002_team_groups'),
    ]

    operations = [migrations.RunPython(add_instinct_to_team, migrations.RunPython.noop)]
