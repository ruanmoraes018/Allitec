RELATORIOS = [
    {
        'perm': 'pedidos.relatorio_pedidos', 'titulo': 'Relatório de Pedidos', 'descricao': 'Relatório geral de pedidos faturados por período.', 
        'icone': 'fa-solid fa-file-invoice', 'view_name': 'relatorio_pedidos',
        'filtros': [
            {'tipo': 'date', 'name': 'dt_ini', 'id': 'data_inicio1', 'label': 'Dt. Início', 'col': '2'},
            {'tipo': 'date', 'name': 'dt_fim', 'id': 'data_fim1', 'label': 'Dt. Final', 'col': '2'},
            {'tipo': 'select', 'name': 'tipo', 'label': 'Tipo', 'col': '2','options': [('resumido', 'Resumido'), ('detalhado', 'Detalhado'),]},
            {'tipo': 'filial', 'name': 'fil', 'id': 'id_filial_user', 'label': 'Filial', 'col': '3'},
            {'tipo': 'cliente', 'name': 'cl', 'id': 'cliente', 'label': 'Cliente', 'col': '3'},
            {'tipo': 'vendedor', 'name': 'vend_r_ped', 'id': 'vendedor_r_ped', 'label': 'Vendedor', 'col': '3'},
        ]
    },
    {
        'perm': 'produtos.relatorio_vendas_produto', 'titulo': 'Relatório de Vendas de Produtos', 'descricao': 'Relatórios de Vendas de Produtos.',
        'icone': 'fa-solid fa-boxes-stacked', 'view_name': 'relatorio_vendas_produto',
        'filtros': [
            {'tipo': 'date', 'name': 'dt_ini_v_p', 'id': 'data_inicio2', 'label': 'Dt. Início', 'col': '2'},
            {'tipo': 'date', 'name': 'dt_fim_v_p', 'id': 'data_fim2', 'label': 'Dt. Final', 'col': '2'},
            {'tipo': 'grupo', 'name': 'grupo', 'id': 'grupo', 'label': 'Grupo', 'col': '4'},
            {'tipo': 'marca', 'name': 'marca', 'id': 'marca', 'label': 'Marca', 'col': '4'},
            {'tipo': 'vendedor', 'name': 'vend', 'id': 'vendedor', 'label': 'Vendedor', 'col': '3'},
            {'tipo': 'select', 'name': 'tipo_v_p', 'label': 'Tipo', 'col': '2','options': [('resumido', 'Resumido'), ('detalhado', 'Detalhado'),]},
            {'tipo': 'select', 'name': 'ordenacao', 'label': 'Ordem', 'col': '3','options': [('qtd', 'Quantidade Vendida'), ('valor', 'Valor Vendido'), ('descricao', 'Descrição'),]},
        ]
    },
    {
        'perm': 'conferencias.relatorio_inventario_valorizado','titulo': 'Inventário Valorizado','descricao': 'Posição atual do estoque com valorização financeira por produto.',
        'icone': 'fa-solid fa-sack-dollar','view_name': 'relatorio_inventario_valorizado',
        'filtros': [
            {'tipo': 'filial','name': 'fil','id': 'fil_inventario','label': 'Filial','col': '3'},
            {'tipo': 'estoque','name': 'est','id': 'est_inventario','label': 'Estoque','col': '3'},
            {'tipo': 'grupo','name': 'grupo','id': 'grupo_inventario','label': 'Grupo','col': '3'},
            {'tipo': 'select','name': 'tipo','label': 'Tipo','col': '3','options': [('resumido', 'Resumido'),('detalhado', 'Detalhado'),]},
        ]
    },
    {
        'perm': 'produtos.relatorio_estoque_critico','titulo': 'Estoque Crítico','descricao': 'Produtos com saldo abaixo do estoque mínimo configurado.',
        'icone': 'fa-solid fa-triangle-exclamation','view_name': 'relatorio-estoque-critico',
        'filtros': [
            {'tipo': 'filial', 'name': 'fil', 'id': 'fil_critico', 'label': 'Filial', 'col': '3'},
            {'tipo': 'estoque', 'name': 'est', 'id': 'est_critico', 'label': 'Estoque', 'col': '3'},
            {'tipo': 'grupo', 'name': 'grupo', 'id': 'grupo_critico', 'label': 'Grupo', 'col': '3'},
        ]
    },
    {
        'perm': 'produtos.relatorio_produtos_sem_movimentacao','titulo': 'Produtos Sem Movimentação','descricao': 'Produtos com saldo disponível sem movimentação de saída no período.',
        'icone': 'fa-solid fa-clock','view_name': 'relatorio-produtos-sem-movimentacao',
        'filtros': [
            {'tipo': 'date', 'name': 'dt_fim', 'id': 'data_parados', 'label': 'Até', 'col': '3'},
            {'tipo': 'select', 'name': 'dias', 'label': 'Sem movimentação', 'col': '3', 'options': [('30', '30 dias'),('60', '60 dias'),('90', '90 dias'),('180', '180 dias'),]},
            {'tipo': 'filial', 'name': 'fil', 'id': 'fil_parados', 'label': 'Filial', 'col': '3'},
            {'tipo': 'grupo', 'name': 'grupo', 'id': 'grupo_parados', 'label': 'Grupo', 'col': '3'},
        ]
    },
    {
        'perm': 'produtos.relatorio_movimentacoes_estoque',
        'titulo': 'Movimentações de Estoque',
        'descricao': 'Histórico detalhado de entradas, saídas, ajustes e transferências de estoque.',
        'icone': 'fa-solid fa-arrows-rotate',
        'view_name': 'relatorio-movimentacoes-estoque',
        'filtros': [
            {
                'tipo': 'date',
                'name': 'dt_ini',
                'id': 'dt_mov_ini',
                'label': 'Data inicial',
                'col': '3'
            },
            {
                'tipo': 'date',
                'name': 'dt_fim',
                'id': 'dt_mov_fim',
                'label': 'Data final',
                'col': '3'
            },
            {
                'tipo': 'filial',
                'name': 'fil',
                'id': 'fil_mov',
                'label': 'Filial',
                'col': '3'
            },
            {
                'tipo': 'estoque',
                'name': 'estoque',
                'id': 'estoque_mov',
                'label': 'Estoque',
                'col': '3'
            },
            {
                'tipo': 'select2-multiple',
                'name': 'tipo',
                'id': 'tipo_mov',
                'label': 'Tipos de movimentação',
                'col': '5',
                'options': [
                    ('ENTRADA', 'Entrada'),
                    ('SAIDA', 'Saída'),
                    ('AJUSTE', 'Ajuste'),
                    ('TRANSFERENCIA', 'Transferência'),
                ],
                'default': [
                    'ENTRADA',
                    'SAIDA',
                    'AJUSTE',
                    'TRANSFERENCIA',
                ]
            },
            {
                'tipo': 'text',
                'name': 'produto',
                'id': 'produto_mov',
                'label': 'Produto (código ou descrição)',
                'col': '5'
            },
        ]
    },
    # {
    #     'perm': 'conferencias.view_conferenciaestoque','titulo': 'Divergências de Conferência','descricao': 'Relatório das divergências e ajustes originados pelas conferências de estoque.',
    #     'icone': 'fa-solid fa-clipboard-check','view_name': 'relatorio_divergencias_conferencia',
    #     'filtros': [
    #         {'tipo': 'date', 'name': 'dt_ini', 'id': 'data_div_ini', 'label': 'Dt. Início', 'col': '3'},
    #         {'tipo': 'date', 'name': 'dt_fim', 'id': 'data_div_fim', 'label': 'Dt. Final', 'col': '3'},
    #         {'tipo': 'filial', 'name': 'fil', 'id': 'fil_div', 'label': 'Filial', 'col': '3'},
    #         {'tipo': 'select', 'name': 'tipo', 'label': 'Tipo', 'col': '3', 'options': [('resumido', 'Resumido'),('detalhado', 'Detalhado'),]},
    #     ]
    # },
]