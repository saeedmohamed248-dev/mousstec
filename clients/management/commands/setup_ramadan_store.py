"""🌙 تجهيز متجر رمضان 3D (/ramadan/): المتجر + المنتجات + الصور — آمن تشغيله أكتر من مرة."""
from django.core.management.base import BaseCommand
from django_tenants.utils import schema_context

from clients import ramadan3d


class Command(BaseCommand):
    help = 'زرع متجر رمضان 3D ومنتجاته وصورها (الناقص بس)'

    def add_arguments(self, parser):
        parser.add_argument('--no-photos', action='store_true', help='المنتجات من غير الصور')

    def handle(self, *args, **opts):
        from clients.models import CatalogItem, CatalogStore
        with schema_context('public'):
            new, shots = ramadan3d.seed(CatalogStore, CatalogItem, photos=not opts['no_photos'])
        self.stdout.write(f'🌙 متجر رمضان: {new} منتج جديد · {shots} صورة جديدة')
