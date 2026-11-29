"""🤖 متجر الروبوتات — mousstec.com/robots: روبوتات Mouss Tec وروبوتات تانية (حجز / شراء / عرض سعر للشركات). public schema."""
from django.apps import AppConfig


class RobotStoreConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'robot_store'
    verbose_name = '🤖 متجر الروبوتات'
