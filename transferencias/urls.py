from django.urls import path
from . import views

urlpatterns = [
    path('lista/', views.lista_transferencias, name='lista_transferencias'),
    path('add/', views.add_transferencia, name='add_transferencia'),
    path('att/<int:codigo>/', views.att_transferencia, name='att_transferencia'),
    path('aprovar/<int:codigo>/', views.aprovar_transferencia, name='aprovar_transferencia'),
    path('cancelar/<int:codigo>/', views.cancelar_transferencia, name='cancelar_transferencia'),
    path('del/<int:codigo>/', views.del_transferencia, name='del_transferencia'),
    path('<int:codigo>/estoque-padrao/', views.estoque_padrao_filial, name='estoque_padrao_filial'),
    path('saldo/', views.saldo_produto_estoque, name='saldo-produto-estoque'),
    path('pdf/<int:codigo>/', views.pdf_transferencia, name='pdf-transferencia'),
]