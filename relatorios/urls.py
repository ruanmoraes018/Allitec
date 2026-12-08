from django.urls import path
from . import views
urlpatterns = [
    path("lista/", views.lista_relatorios, name='lista-relatorios'),
    path("rel.ped/", views.relatorio_pedidos, name='relatorio_pedidos'),
    path("rel.vend.prod/", views.relatorio_produtos_vendidos, name='relatorio_vendas_produto'),
    path('rel.inv.vl/',views.relatorio_inventario_valorizado,name='relatorio_inventario_valorizado'),
    path('rel.est.crit/',views.relatorio_estoque_critico,name='relatorio-estoque-critico'),
    path('rel.prod.s.mov/',views.relatorio_produtos_sem_movimentacao,name='relatorio-produtos-sem-movimentacao'),
    path('rel.mov.est/',views.relatorio_movimentacoes_estoque,name='relatorio-movimentacoes-estoque'),
    path('rel.sug.compras/',views.relatorio_sugestao_compras,name='relatorio_sugestao_compras'),
]