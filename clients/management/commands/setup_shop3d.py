"""🧊 تجهيز متجر منتجات الـ3D العام (/3d/): المتجر + المنتجات + تنزيل الصور الناقصة — آمن يتكرر."""
from django.core.management.base import BaseCommand
from django_tenants.utils import schema_context

from clients import shop3d, store3d


class Command(BaseCommand):
    help = 'زرع متجر منتجات الـ3D العام وتنزيل صوره (الناقص بس)'

    def add_arguments(self, parser):
        parser.add_argument('--no-photos', action='store_true', help='المنتجات من غير تنزيل الصور')

    def handle(self, *args, **opts):
        from clients.models import CatalogItem, CatalogStore
        with schema_context('public'):
            new, shots, failed = shop3d.seed(
                CatalogStore, CatalogItem, fetch=None if opts['no_photos'] else shop3d.fetch_image)
            extra, pics = (0, 0) if opts['no_photos'] else store3d.seed(CatalogStore, CatalogItem)
        self.stdout.write(f'🧊 متجر الـ3D: {new} منتج جديد · {shots} صورة جديدة · {failed} صورة فشلت'
                          f' · {extra} منتج بصورتين ({pics} صورة)')
