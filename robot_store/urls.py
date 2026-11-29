from django.urls import path

from . import views

app_name = 'robots'

urlpatterns = [
    path('', views.index, name='index'),
    path('order/<uuid:code>/', views.order_done, name='order_done'),
    path('<str:slug>/', views.product, name='product'),
    path('<str:slug>/order/', views.order, name='order'),
]
