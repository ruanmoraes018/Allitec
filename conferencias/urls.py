from django.urls import path
from . import views
urlpatterns = [
    path("lista/", views.lista_conferencias, name='lista-conferencias'),
    path("lista_ajax/", views.lista_conferencias_ajax, name='lista_conferencias_ajax'),
    path("abrir/", views.abrir_conferencia, name='abrir_conferencia'),
    path("att/<int:codigo>/", views.att_conferencia, name='att-conferencia'),
    path("del/<int:codigo>/", views.del_conferencia, name='del-conferencia'),
    path('ler-codigo/<int:codigo>/',views.ler_codigo_conferencia,name='ler_codigo_conferencia'),
    path('atualizar-quantidade/<int:codigo>/',views.atualizar_quantidade_conferencia,name='atualizar_quantidade_conferencia'),
    path('marcar-nao-localizado/<int:codigo>/',views.marcar_item_nao_localizado,name='marcar_item_nao_localizado'),
    path('revisar/<int:codigo>/',views.revisar_conferencia_ajax,name='revisar-conferencia'),
    path('pdf/<int:codigo>/',views.imprimir_conferencia_pdf,name='imprimir-conferencia-pdf'),
    path('aprovar/<int:codigo>/',views.aprovar_conferencia,name='aprovar-conferencia'),
    path('baixar_matriz/<int:codigo>/',views.baixar_matriz_conferencia,name='baixar_matriz_conferencia'),
    path('importar_matriz/<int:codigo>/',views.importar_matriz_conferencia,name='importar_matriz_conferencia'),
]
