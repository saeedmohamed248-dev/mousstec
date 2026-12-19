from django.urls import path, re_path

from . import inbox, mcp, oauth

urlpatterns = [
    re_path(r'^\.well-known/oauth-protected-resource(?P<suffix>/.*)?$', oauth.protected_resource_metadata,
            name='claude_mcp_resource_metadata'),
    re_path(r'^\.well-known/oauth-authorization-server(?P<suffix>/.*)?$', oauth.authorization_server_metadata,
            name='claude_mcp_as_metadata'),
    re_path(r'^mcp/oauth/register/?$', oauth.register, name='claude_mcp_register'),
    re_path(r'^mcp/oauth/authorize/?$', oauth.authorize, name='claude_mcp_authorize'),
    re_path(r'^mcp/oauth/token/?$', oauth.token, name='claude_mcp_token'),
    re_path(r'^mcp/oauth/revoke/?$', oauth.revoke, name='claude_mcp_revoke'),
    re_path(r'^mcp/?$', mcp.mcp_endpoint, name='claude_mcp'),

    # 📨 صندوق رسايل الوكلاء (Claude ↔ instinct)
    path('agent-inbox/', inbox.inbox_list, name='agent_inbox'),
    path('agent-inbox/goals/', inbox.team_goals, name='team_goals'),
    path('agent-inbox/trials/', inbox.team_trials, name='team_trials'),
    path('agent-inbox/members/', inbox.team_members, name='team_members'),
    path('agent-inbox/pricing/', inbox.team_pricing, name='team_pricing'),
    path('agent-inbox/login/', inbox.InboxLoginView.as_view(), name='agent_inbox_login'),
    path('agent-inbox/logout/', inbox.inbox_logout, name='agent_inbox_logout'),
    path('agent-inbox/<int:pk>/', inbox.inbox_thread, name='agent_inbox_thread'),
    path('agent-inbox/file/<int:pk>/', inbox.inbox_file, name='agent_inbox_file'),
]
