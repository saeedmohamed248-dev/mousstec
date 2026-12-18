"""🔒 حساب الوكيل (مجموعة agent_inbox_only) مايشوفش غير صندوق الرسايل على الدومين الرئيسي."""
from django.db import connection
from django.shortcuts import redirect

from .inbox import INBOX_URL, is_inbox_only

_ALLOWED = (INBOX_URL, '/static/', '/favicon.ico', '/i18n/', '/account/mfa/')


class AgentInboxOnlyMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, 'user', None)
        if (user is not None and getattr(connection, 'schema_name', 'public') == 'public'
                and not request.path.startswith(_ALLOWED) and is_inbox_only(user)):
            if request.method != 'GET' or request.path.startswith('/api/'):
                from django.http import HttpResponseForbidden
                return HttpResponseForbidden('agent inbox only')
            return redirect(INBOX_URL)
        return self.get_response(request)
