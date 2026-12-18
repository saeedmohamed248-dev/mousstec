"""⏳ مهام الخلفية لمساحة الفريق."""
from celery import shared_task


@shared_task(name='claude_connector.tasks.send_team_notification', ignore_result=True)
def send_team_notification(thread_id):
    from .notify import send_now
    send_now(thread_id)
