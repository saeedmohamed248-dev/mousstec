"""👥 أعضاء الفريق — صاحب المنصة بيضيف عضو ويختار دوره من مكان واحد سهل.

كل دور = مجموعة جاهزة من المجموعات (مفيش صلاحيات خام ولا staff ولا superuser).
الحسابات دي دايمًا مش staff ومش superuser، والصفحة مابتلمسش حساب سوبر أدمن أو staff خالص.
الباسورد بيكتبه صاحب المنصة بإيده — الكود عمره ما بيولّد باسورد ولا بيغيّر باسورد عضو موجود.
"""
from __future__ import annotations

from django.contrib.auth import get_user_model, password_validation
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.translation import gettext as _t
from django.utils.translation import gettext_lazy as _

from .models import INBOX_GROUP, TEAM_SECTION_GROUPS

# الدور ⇐ المجموعات. أول دور هو الافتراضي في الفورم.
ROLES = {
    'agent': (_("وكيل الفريق — رسايل + أهداف"), (INBOX_GROUP, TEAM_SECTION_GROUPS['goals'])),
    'agent_trials': (_("وكيل + متابعة التجارب"),
                     (INBOX_GROUP, TEAM_SECTION_GROUPS['goals'], TEAM_SECTION_GROUPS['trials'])),
    'inbox': (_("رسايل بس"), (INBOX_GROUP,)),
}
TEAM_GROUPS = (INBOX_GROUP, *TEAM_SECTION_GROUPS.values())


def role_choices():
    return [(key, label) for key, (label, _groups) in ROLES.items()]


def role_of(group_names) -> str:
    names = set(group_names) & set(TEAM_GROUPS)
    for key, (_label, groups) in ROLES.items():
        if names == set(groups):
            return key
    return 'custom'


def role_label(key) -> str:
    if key in ROLES:
        return str(ROLES[key][0])
    return _t("صلاحيات خاصة")


def is_manageable(user) -> bool:
    """الصفحة بتعدّل بس حسابات الفريق العادية — أي سوبر أدمن أو staff برّه إيدها."""
    return not user.is_superuser and not user.is_staff


def members():
    """أعضاء الفريق: أي حساب عادي في مجموعة من مجموعات الفريق + أصحاب المنصة للعرض بس."""
    U = get_user_model()
    rows = []
    for u in U.objects.filter(is_superuser=True, is_active=True).order_by('username'):
        rows.append({'user': u, 'role': 'owner', 'role_label': _t("صاحب المنصة"), 'manageable': False})
    team = (U.objects.filter(groups__name__in=TEAM_GROUPS, is_superuser=False)
            .distinct().prefetch_related('groups').order_by('-is_active', 'username'))
    for u in team:
        key = role_of(g.name for g in u.groups.all())
        rows.append({'user': u, 'role': key, 'role_label': role_label(key), 'manageable': is_manageable(u)})
    return rows


def _set_role(user, role):
    if role not in ROLES:
        raise ValidationError(_t("اختار دور من القايمة."))
    wanted = [Group.objects.get_or_create(name=n)[0] for n in ROLES[role][1]]
    user.groups.remove(*Group.objects.filter(name__in=TEAM_GROUPS))
    user.groups.add(*wanted)


def add_member(*, name, username, role, password, password2):
    """عضو جديد بالدور اللي اتختار — مش staff ومش superuser أبدًا."""
    U = get_user_model()
    name = (name or '').strip()[:150]
    username = (username or '').strip()
    errors = []
    if not username:
        errors.append(_t("اكتب اسم الدخول."))
    else:
        try:
            U.username_validator(username)
        except ValidationError:
            errors.append(_t("اسم الدخول يكون حروف إنجليزي وأرقام و . @ + - _ بس، من غير مسافات."))
        if len(username) > 150:
            errors.append(_t("اسم الدخول طويل قوي."))
        if U.objects.filter(username__iexact=username).exists():
            errors.append(_t("اسم الدخول ده موجود قبل كده."))
    if role not in ROLES:
        errors.append(_t("اختار دور من القايمة."))
    if not password:
        errors.append(_t("اكتب الباسورد."))
    elif password != password2:
        errors.append(_t("الباسورد والتأكيد مش زي بعض."))
    else:
        try:
            password_validation.validate_password(password, U(username=username, first_name=name))
        except ValidationError as e:
            errors.extend(e.messages)
    if errors:
        raise ValidationError(errors)
    with transaction.atomic():
        user = U.objects.create_user(username=username, password=password, first_name=name,
                                     is_staff=False, is_superuser=False)
        _set_role(user, role)
    return user


def update_member(user, *, role=None, active=None):
    if not is_manageable(user):
        raise ValidationError(_t("الحساب ده مينفعش يتعدّل من هنا."))
    with transaction.atomic():
        if role is not None:
            _set_role(user, role)
        if active is not None and user.is_active != active:
            user.is_active = active
            user.save(update_fields=['is_active'])
    return user
