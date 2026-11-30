"""«📦 الروبوت المتعلّم»: what a shop's robot learned — Gemini's voice, its ears' fixes, the
sentences it understands — packed for a new robot (robot/knowledge_pack.py).

    python manage.py robot_knowledge export --schema=<shop> --file=mouss-learned.zip
    python manage.py robot_knowledge import --schema=<new shop> --file=mouss-learned.zip
"""

from django.core.management.base import BaseCommand, CommandError
from django_tenants.utils import schema_context


class Command(BaseCommand):
    help = "Export / import what the robot learned (voices, ear fixes, understood sentences)."

    def add_arguments(self, parser):
        parser.add_argument("action", choices=["export", "import"])
        parser.add_argument("--schema", required=True)
        parser.add_argument("--file", required=True)

    def handle(self, *args, action, schema, file, **options):
        from robot import knowledge_pack

        with schema_context(schema):
            if action == "export":
                data = knowledge_pack.export()
                with open(file, "wb") as out:
                    out.write(data)
                self.stdout.write(self.style.SUCCESS(f"✅ {file} ({len(data) // 1024} KB)"))
                return
            try:
                with open(file, "rb") as src:
                    got = knowledge_pack.load(src.read())
            except (OSError, ValueError, KeyError) as exc:
                raise CommandError(f"couldn't read {file}: {exc}") from exc
            self.stdout.write(self.style.SUCCESS(
                f"✅ voices {got['voices']} · ear fixes {got['fixes']} · sentences {got['meanings']}"))
