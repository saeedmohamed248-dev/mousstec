from django.urls import path

from . import demo, views

app_name = 'robots'

urlpatterns = [
    path('', views.index, name='index'),
    path('try/', demo.try_page, name='try'),
    path('try/code/', demo.try_code, name='try_code'),
    path('try/start/', demo.try_start, name='try_start'),
    path('try/ask/', demo.try_ask, name='try_ask'),
    path('try/say/', demo.try_say, name='try_say'),
    path('order/<uuid:code>/', views.order_done, name='order_done'),
    path('order/<uuid:code>/pay/', views.order_pay, name='order_pay'),
    path('<str:slug>/', views.product, name='product'),
    path('<str:slug>/order/', views.order, name='order'),
]
