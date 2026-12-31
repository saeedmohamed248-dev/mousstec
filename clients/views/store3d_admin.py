"""🎛️ التحكم في منتجات رمضان والـ3D من السوبر أدمن (/superadmin/store3d/) — لصاحب المنصة بس.

المتجرين (إظهار/إخفاء + الكلام اللي فوق الصفحة)، كل المنتجات ببحث وفلاتر، تعديل بالجملة، وصفحة لكل منتج فيها
كل حاجة بتظهر للعميل: الأسماء، الأوصاف، النوع، لمين، المقاسات، الألوان، والصورتين (العادية والرمضانية).
"""
import csv
import io
import re
import uuid
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode

from django import forms
from django.contrib import messages
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.paginator import Paginator
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _, gettext_lazy as _l
from django.views.decorators.http import require_POST

from clients import ramadan3d, shop3d, store3d
from clients.catalog_options import COLORS
from clients.models import CatalogItem, CatalogStore
from clients.permissions import platform_owner_required
from clients.services.search_text import text_filter

BASE = '/superadmin/store3d/'
PER_PAGE = 60
IMAGE_MAX = 8 * 1024 * 1024
ALL_KINDS = tuple(dict(ramadan3d.KINDS + shop3d.KINDS).items())


def _webp(upload):
    """الصورة المرفوعة WEBP بحد أقصى ١٤٠٠ بكسل (الفورم اتأكد إنها صورة فعلاً)."""
    from PIL import Image, ImageOps
    upload.seek(0)
    img = ImageOps.exif_transpose(Image.open(upload)).convert('RGB')
    img.thumbnail((1400, 1400))
    out = io.BytesIO()
    img.save(out, 'WEBP', quality=86, method=5)
    return ContentFile(out.getvalue())


def _pairs(text):
    """كل سطر «عربي | English» ⇒ ["عربي", "English"] (من غير | الاتنين زي بعض)."""
    out = []
    for line in (text or '').splitlines():
        ar, _sep, en = line.partition('|')
        if ar.strip():
            out.append([ar.strip()[:80], (en.strip() or ar.strip())[:80]])
    return out


def parse_tiers(text):
    """«1-10 = 90» لكل سطر (أو بفاصلة)، والأخيرة «150+ = 40» ⇒ [[1, 10, 90], [150, None, 40]]. فاضي ⇒ من غير سعر."""
    out, last = [], 0
    text = (text or '').translate(str.maketrans('٠١٢٣٤٥٦٧٨٩', '0123456789'))
    for part in filter(None, (p.strip() for p in re.split(r'[\n,،]', text))):
        m = re.fullmatch(r'(\d{1,6})\s*(?:-\s*(\d{1,6})|(\+))\s*=\s*(\d{1,7})', part)
        lo, hi = (int(m[1]), int(m[2]) if m[2] else None) if m else (0, None)
        # الشرايح لازم ورا بعض من غير فجوة ولا تداخل، والمفتوحة (+) آخر واحدة
        if not m or lo < 1 or last is None or lo != last + 1 or (hi is not None and hi < lo) or int(m[4]) < 1:
            raise forms.ValidationError(_('اكتب كل شريحة كده: 1-10 = 90، ورا بعض من ١، والأخيرة 11+ = 75.'))
        out.append([lo, hi, int(m[4])])
        last = hi
    return out


def tiers_text(opts):
    return '\n'.join(f'{lo}-{hi} = {p}' if hi else f'{lo}+ = {p}'
                     for lo, hi, p in ((opts or {}).get('prices') or {}).get('tiers') or [])


class ItemForm(forms.ModelForm):
    kind = forms.ChoiceField(label=_l('نوع المنتج'), choices=ALL_KINDS)
    audience = forms.MultipleChoiceField(label=_l('المنتج لمين؟'), widget=forms.CheckboxSelectMultiple,
                                         choices=[(a[0], a[1]) for a in ramadan3d.AUDIENCES])
    sizes = forms.CharField(label=_l('المقاسات (كل سطر: عربي | English)'), required=False,
                            widget=forms.Textarea(attrs={'rows': 3}))
    tiers = forms.CharField(label=_l('السعر اللي بيظهر للعميل حسب الكمية (كل سطر: 1-10 = 90)'), required=False,
                            widget=forms.Textarea(attrs={'rows': 4, 'dir': 'ltr'}))
    unit = forms.ChoiceField(label=_l('السعر لـ'), choices=(('piece', _l('القطعة')), ('set4', _l('الطقم (٤ قطع)'))))
    colors = forms.MultipleChoiceField(label=_l('الألوان'), required=False, widget=forms.CheckboxSelectMultiple)
    photo = forms.ImageField(label=_l('الصورة الأساسية'), required=False)
    photo2 = forms.ImageField(label=_l('الصورة التانية'), required=False)
    drop_photo2 = forms.BooleanField(label=_l('امسح الصورة التانية'), required=False)

    class Meta:
        model = CatalogItem
        fields = ['store', 'title', 'title_en', 'description', 'description_en', 'price_from', 'sort', 'is_active']
        widgets = {'description': forms.Textarea(attrs={'rows': 4}), 'description_en': forms.Textarea(attrs={'rows': 4})}
        labels = {'store': _l('المتجر'), 'title_en': _l('الاسم بالإنجليزي'), 'description_en': _l('الوصف بالإنجليزي'),
                  'sort': _l('الترتيب (الأصغر الأول)'), 'is_active': _l('ظاهر للعملاء')}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['store'].queryset = CatalogStore.objects.filter(slug__in=store3d.SLUGS)
        self.fields['price_from'].min_value = 0
        opts = self.instance.options or {}
        # لون قديم مش في القايمة يفضل موجود بدل ما يضيع مع أول حفظ
        extra = [(c, c) for c in opts.get('colors') or [] if c not in COLORS]
        self.fields['colors'].choices = [(k, v[0]) for k, v in COLORS.items()] + extra
        if self.instance.pk:
            self.initial.update(tiers=tiers_text(opts), unit=(opts.get('prices') or {}).get('unit') or 'piece')
            self.initial.update(kind=opts.get('kind'), audience=opts.get('for') or [], colors=opts.get('colors') or [],
                                sizes='\n'.join(f'{a} | {b}' for a, b in opts.get('sizes') or []))
        else:
            self.initial.update(sizes='زي الصورة | As pictured\n' + ' | '.join(ramadan3d.SIZE_CUSTOM),
                                colors=[c for c in shop3d.COLORS if c in COLORS], is_active=True)

    def clean_price_from(self):
        v = self.cleaned_data.get('price_from')
        if v is not None and v < 0:
            raise forms.ValidationError(_('السعر مينفعش يبقى بالسالب.'))
        return v

    def clean_tiers(self):
        return parse_tiers(self.cleaned_data.get('tiers'))

    def _clean_photo(self, name):
        img = self.cleaned_data.get(name)
        if img and img.size > IMAGE_MAX:
            raise forms.ValidationError(_('الصورة أكبر من ٨ ميجا — صغّرها وجرّب تاني.'))
        return img

    def clean_photo(self):
        img = self._clean_photo('photo')
        if not img and not self.instance.image:
            raise forms.ValidationError(_('حط صورة للمنتج.'))
        return img

    def clean_photo2(self):
        return self._clean_photo('photo2')

    def save(self, commit=True):
        item, d = super().save(commit=False), self.cleaned_data
        opts = dict(item.options or {})
        opts.setdefault('key', f'admin-{uuid.uuid4().hex[:10]}')     # مفتاح ثابت ⇒ النشر مايكرّرش المنتج
        opts.setdefault('shapes', ramadan3d.SHAPES)
        opts.setdefault('finishes', ramadan3d.FINISHES)
        opts.update({'kind': d['kind'], 'for': d['audience'], 'colors': d['colors'], 'sizes': _pairs(d['sizes']),
                     # بنحفظها حتى لو فاضية ⇒ النشر مايرجّعش السعر اللي اتشال
                     'prices': {**(opts.get('prices') or {}), 'unit': d['unit'], 'tiers': d['tiers']}})
        name = f"{store3d.STORAGE_DIR}/{opts['key']}"
        if d.get('photo'):
            item.image.name = default_storage.save(f'{name}.webp', _webp(d['photo']))
            opts['own_photo'] = True      # صورة حقيقية من الأدمن ⇒ جملة «تصميم بالكمبيوتر» تتشال
        if d.get('photo2'):
            opts['image2'] = default_storage.save(f'{name}-2.webp', _webp(d['photo2']))
        elif d.get('drop_photo2'):
            opts.pop('image2', None)
        item.options = opts
        if not item.category:
            item.category, item.icon = 'gifts', 'fa-cube'
        item.save()
        return item


class StoreForm(forms.ModelForm):
    class Meta:
        model = CatalogStore
        fields = ['is_active', 'description', 'description_en']
        widgets = {'description': forms.Textarea(attrs={'rows': 2}), 'description_en': forms.Textarea(attrs={'rows': 2})}
        labels = {'is_active': _l('الصفحة ظاهرة للعملاء'), 'description': _l('الكلام اللي فوق الصفحة'),
                  'description_en': _l('نفس الكلام بالإنجليزي')}


def _filtered(params):
    items = CatalogItem.objects.filter(store__slug__in=store3d.SLUGS).select_related('store')
    f = {k: (params.get(k) or '').strip()[:80] for k in ('store', 'kind', 'for', 'show', 'photo', 'q')}
    if f['store'] in store3d.SLUGS:
        items = items.filter(store__slug=f['store'])
    if f['kind']:
        items = items.filter(options__kind=f['kind'])
    if f['for']:
        items = items.filter(options__for__contains=[f['for']])
    if f['show'] in ('on', 'off'):
        items = items.filter(is_active=f['show'] == 'on')
    if f['photo'] == 'two':
        items = items.filter(options__has_key='image2')
    elif f['photo'] == 'one':
        items = items.exclude(options__has_key='image2')
    if f['q']:
        items = items.filter(text_filter(f['q'], ('title', 'title_en', 'description', 'description_en')))
    return items.order_by('sort', 'id'), f


@platform_owner_required
def dashboard(request):
    items, f = _filtered(request.GET)
    page = Paginator(items, PER_PAGE).get_page(request.GET.get('page'))
    names = dict(ALL_KINDS)
    for it in page.object_list:
        it.kind_name = names.get((it.options or {}).get('kind'), '—')
        it.photo2 = store3d.second_url(it)
        it.prices = ramadan3d.price_info(it)
    stores = list(CatalogStore.objects.filter(slug__in=store3d.SLUGS).order_by('-slug'))
    for s in stores:
        s.form = StoreForm(instance=s, prefix=f's{s.pk}')
        s.total, s.shown = s.items.count(), s.items.filter(is_active=True).count()
        s.page_url = '/ramadan/' if s.slug == ramadan3d.STORE_SLUG else '/3d/'
    qs = urlencode({k: v for k, v in f.items() if v})
    return render(request, 'clients/saas_admin/store3d.html', {
        'page': page, 'f': f, 'qs': qs, 'stores': stores, 'kinds': ALL_KINDS, 'audiences': ramadan3d.AUDIENCES,
        'back': request.get_full_path()})


@platform_owner_required
@require_POST
def store_save(request, pk):
    store = get_object_or_404(CatalogStore, pk=pk, slug__in=store3d.SLUGS)
    form = StoreForm(request.POST, instance=store, prefix=f's{store.pk}')
    if form.is_valid():
        form.save()
        messages.success(request, _('اتحفظ.'))
    else:
        messages.error(request, _('راجع البيانات وجرّب تاني.'))
    return redirect(BASE)


def _back(request):
    """الرجوع لنفس الفلتر — جوه الصفحة دي بس (مفيش redirect لبره)."""
    back = request.POST.get('back') or ''
    return redirect(back if back.startswith(BASE) else BASE)


@platform_owner_required
@require_POST
def bulk(request):
    """تعديل بالجملة: المتعلّم عليهم، أو كل نتيجة الفلتر الحالي."""
    if request.POST.get('scope') == 'all':
        items = _filtered(request.POST)[0]
    else:
        ids = [int(i) for i in request.POST.getlist('ids') if i.isdigit()]
        items = CatalogItem.objects.filter(store__slug__in=store3d.SLUGS, pk__in=ids)
    # ids ثابتة: التعديل نفسه ممكن يخرّج المنتج من الفلتر في النص
    pks = list(items.values_list('pk', flat=True))
    items = CatalogItem.objects.filter(pk__in=pks)
    act, val = request.POST.get('action'), request.POST.get('value', '').strip()
    if not pks:
        messages.error(request, _('علّم على منتج واحد على الأقل.'))
    elif act in ('show', 'hide'):
        items.update(is_active=act == 'show')
        messages.success(request, _('اتعدّل %(n)s منتج.') % {'n': len(pks)})
    elif act == 'tiers':
        try:
            tiers = parse_tiers(val)
        except forms.ValidationError as e:
            messages.error(request, e.messages[0])
            return _back(request)
        changed = list(items)
        for it in changed:
            old = (it.options or {}).get('prices') or {}
            it.options = {**(it.options or {}), 'prices': {**old, 'unit': old.get('unit') or 'piece', 'tiers': tiers}}
        CatalogItem.objects.bulk_update(changed, ['options'], batch_size=200)
        messages.success(request, _('اتعدّل %(n)s منتج.') % {'n': len(pks)})
    elif act in ('sell_on', 'sell_off'):
        # 🛒 السلة والدفع المقدّم للمنتجات اللي عليها سعر، أو السعر للعرض والطلب بـ«اطلب سعر»
        changed = [it for it in items if ((it.options or {}).get('prices') or {}).get('tiers')]
        for it in changed:
            prices = {k: v for k, v in it.options['prices'].items() if k != 'quote'}
            it.options = {**it.options, 'prices': prices if act == 'sell_on' else {**prices, 'quote': True}}
        CatalogItem.objects.bulk_update(changed, ['options'], batch_size=200)
        messages.success(request, _('اتعدّل %(n)s منتج.') % {'n': len(changed)})
    elif act == 'price':
        try:
            price = Decimal(val) if val else None
            if price is not None and not (price.is_finite() and 0 <= price < 10 ** 9):
                raise InvalidOperation
        except InvalidOperation:
            messages.error(request, _('اكتب السعر رقم.'))
            return _back(request)
        items.update(price_from=price)
        messages.success(request, _('اتعدّل %(n)s منتج.') % {'n': len(pks)})
    elif (act == 'kind' and val in dict(ALL_KINDS)) or (act in ('for_add', 'for_del') and val in ramadan3d.AUDIENCE_KEYS):
        changed = []
        for it in items:
            opts = dict(it.options or {})
            who = [w for w in opts.get('for') or [] if w != val]
            if act == 'kind':
                opts['kind'] = val
            else:
                opts['for'] = who + [val] if act == 'for_add' else who
            it.options = opts
            changed.append(it)
        CatalogItem.objects.bulk_update(changed, ['options'], batch_size=200)
        messages.success(request, _('اتعدّل %(n)s منتج.') % {'n': len(pks)})
    else:
        messages.error(request, _('اختار التعديل المطلوب.'))
    return _back(request)


@platform_owner_required
def item_edit(request, pk=None):
    item = get_object_or_404(CatalogItem, pk=pk, store__slug__in=store3d.SLUGS) if pk else None
    form = ItemForm(request.POST or None, request.FILES or None, instance=item)
    if request.method == 'POST' and form.is_valid():
        item = form.save()
        messages.success(request, _('اتحفظ.'))
        return redirect('store3d_admin_item', pk=item.pk)
    return render(request, 'clients/saas_admin/store3d_item.html', {
        'form': form, 'item': item, 'photo2': store3d.second_url(item) if item else '',
        'own': bool(item) and str((item.options or {}).get('key', '')).startswith('admin-')})


@platform_owner_required
@require_POST
def item_delete(request, pk):
    """المسح للي اتضاف من هنا بس: منتجات المشروع لو اتمسحت بترجع مع أول نشر، فبنخفيها."""
    item = get_object_or_404(CatalogItem, pk=pk, store__slug__in=store3d.SLUGS)
    if str((item.options or {}).get('key', '')).startswith('admin-'):
        item.delete()
        messages.success(request, _('اتمسح.'))
    else:
        CatalogItem.objects.filter(pk=pk).update(is_active=False)
        messages.success(request, _('اتخفى من الموقع.'))
    return redirect(BASE)


def _cell(v):
    """خلية Excel بتبدأ بـ = + - @ بتتنفّذ كمعادلة ⇒ نسبقها بـ '."""
    v = '' if v is None else str(v)
    return "'" + v if v[:1] in ('=', '+', '-', '@', '\t', '\r') else v


@platform_owner_required
def export(request):
    items, _f = _filtered(request.GET)
    resp = HttpResponse('\ufeff', content_type='text/csv; charset=utf-8')
    resp['Content-Disposition'] = 'attachment; filename="products-3d.csv"'
    w = csv.writer(resp)
    w.writerow(['sku', 'title_ar', 'title_en', 'description_ar', 'description_en', 'kind', 'for', 'size', 'colors',
                'price_tiers', 'price_from', 'active', 'image', 'image2', 'page'])
    for it in items.iterator(chunk_size=500):
        o = it.options or {}
        size = (o.get('sizes') or [['', '']])[0][0]
        img, img2 = it.image.url if it.image else '', store3d.second_url(it)
        w.writerow([_cell(v) for v in (
            o.get('key'), it.title, it.title_en, it.description, it.description_en, o.get('kind'),
            '، '.join(o.get('for') or []), size, '، '.join(o.get('colors') or []),
            tiers_text(o).replace('\n', ', '), it.price_from,
            1 if it.is_active else 0, img and request.build_absolute_uri(img),
            img2 and request.build_absolute_uri(img2),
            request.build_absolute_uri(f'/marketplace/catalog/item/{it.item_code}/'))])
    return resp
