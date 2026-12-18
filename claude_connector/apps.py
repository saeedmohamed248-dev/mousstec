"""
🔌 وصلة Claude (MCP) — Claude بيوصل لبيانات المنصة من غير متصفح.

سيرفر MCP جوه الموقع نفسه (``/mcp/``) محمي بـ OAuth: صاحب المنصة بيضيفه في Claude
كـ «custom connector» ويسجّل دخول بحساب السوبر أدمن بتاعه مرة واحدة، وبعدها Claude
يقدر يقرا العملا والتجارب والطلبات ويعمل عمليات محدودة (ملاحظة، تمديد تجربة، كود خصم
لحد ٤٠٪، متابعة إيصال اتأكّد) — كل نداء بيتسجّل في سجل المراجعة.
"""
from django.apps import AppConfig


class ClaudeConnectorConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'claude_connector'
    verbose_name = '🔌 وصلة Claude (MCP)'
