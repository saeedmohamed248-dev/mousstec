"""⚡ ويب سوكيت مساحة الفريق (claude_connector/consumers.py)."""
from django.urls import path

from claude_connector.consumers import TeamInboxConsumer

websocket_urlpatterns = [
    path("ws/agent-inbox/", TeamInboxConsumer.as_asgi()),
]
