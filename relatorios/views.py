from django.contrib.auth.decorators import login_required, permission_required
from django.shortcuts import render
from filiais.models import Filial
from .config import RELATORIOS
from datetime import datetime, time, timedelta
from django.utils import timezone
from django.template.loader import render_to_string
from weasyprint import HTML, CSS
from django.db.models import (Sum,F,DecimalField,Count, ExpressionWrapper, OuterRef, Subquery, Q)
from django.db.models.functions import Coalesce
from django.http import HttpResponse
from decimal import Decimal
from pedidos.models import Pedido, PedidoProduto
from grupos.models import Grupo
from estoques.models import Estoque
from clientes.models import Cliente
from vendedores.models import Vendedor
from marcas.models import Marca
from produtos.models import SaldoEstoque, MovimentoEstoque, Produto

def parse_date_br(date_str):
    try:
        return datetime.strptime(date_str, "%d/%m/%Y").date()
    except (ValueError, TypeError):
        return None

def inicio_dia(d):
    return timezone.make_aware(datetime.combine(d, time.min))

@login_required
def lista_relatorios(request):
    empresa = request.user.empresa
    relatorios = [rel for rel in RELATORIOS if request.user.has_perm(rel['perm'])]
    filiais = Filial.objects.filter(empresa=empresa).order_by('codigo')
    grupos = Grupo.objects.filter(empresa=empresa).order_by('nome_grupo')
    estoques = Estoque.objects.filter(empresa=empresa,filial__empresa=empresa).select_related('filial').order_by('codigo')
    clientes = Cliente.objects.filter(empresa=empresa).order_by('codigo')
    vendedores = Vendedor.objects.filter(empresa=empresa).order_by('codigo')
    marcas = Marca.objects.filter(empresa=empresa).order_by('nome_marca')
    return render(request, 'relatorios/lista.html', {
        'relatorios':relatorios,'filiais':filiais,'grupos':grupos,'estoques':estoques,'clientes':clientes,'vendedores':vendedores,'marcas':marcas,
    })

@login_required
def relatorio_pedidos(request):
    pedidos = (Pedido.objects.filter(empresa=request.user.empresa).select_related('cli', 'vendedor', 'vinc_fil').prefetch_related('itens__produto', 'formas_pgto__forma_pgto') .order_by('codigo'))
    # FILTROS
    tipo = request.GET.get('tipo', 'resumido')
    dt_ini = request.GET.get('dt_ini')
    dt_fim = request.GET.get('dt_fim')
    cli = request.GET.get('cl')
    fil = request.GET.get('fil')
    vend = request.GET.get('vend_r_ped')
    filial = None
    if dt_ini:
        dt_ini = parse_date_br(dt_ini)
        if dt_ini:pedidos = pedidos.filter(dt_emi__gte=inicio_dia(dt_ini))
    if dt_fim:
        dt_fim = parse_date_br(dt_fim)
        if dt_fim:pedidos = pedidos.filter(dt_emi__lt=inicio_dia(dt_fim + timedelta(days=1)))
    if cli: pedidos = pedidos.filter(cli__codigo=cli)
    # Filtro por Filial
    if fil:
        pedidos = pedidos.filter(vinc_fil__codigo=fil)
        filial = Filial.objects.filter(codigo=fil, empresa=request.user.empresa).first()
    # Filtro por Vendedor
    if vend: pedidos = pedidos.filter(vendedor__codigo=vend)
    pedidos = pedidos.filter(situacao='Faturado')
    total_pedidos = pedidos.count()
    valor_total = pedidos.aggregate(total=Sum('total'))['total'] or Decimal('0.00')
    context = {'pedidos': pedidos, 'tipo': tipo, 'dt_ini': dt_ini, 'dt_fim': dt_fim, 'fil': filial, 'total_pedidos': total_pedidos, 'valor_total': valor_total,}
    print("QS:", dict(request.GET))
    print("EMPRESA:", request.user.empresa_id, request.user.username)
    print("PEDIDOS:", list(pedidos.values_list('codigo', flat=True)))
    html_string = render_to_string('relatorios/pedidos.html', context, request=request)
    pdf = HTML(string=html_string, base_url=request.build_absolute_uri('/')).write_pdf(
        stylesheets=[
            CSS(string="""
                @page {
                    size: A4 landscape; margin: 10mm;
                    @bottom-right { content: "Página " counter(page) " de " counter(pages); font-size: 10px; font-weight: bold; }
                    @bottom-left { content: "By Allitec Sistemas"; font-size: 10px; font-weight: bold; font-style: italic; }
                }
                body {font-family: Arial, sans-serif; font-size: 11px; color: #222;}
                h1 {margin-bottom: 5px;}
                .titulo {text-align: center;}
                .subtitulo {margin-bottom: 20px; color: #666; font-weight: bold;}
                .pedido-box {border: 1px solid #cfcfcf; margin-bottom: 20px;  padding: 10px; border-radius: 5px;}
                .pedido-header {background: #f2f2f2; padding: 8px; margin-bottom: 10px; font-weight: bold;}
                table {width: 100%; border-collapse: collapse; margin-top: 10px;}
                th {background: #f2f2f2;}
                th, td {border: 1px solid #ccc; padding: 5px;}
                .right {text-align: right;}
                .center {text-align: center;}
                .total-geral {margin-top: 20px; font-size: 14px; font-weight: bold; float: right;}
                .total-pedidos {margin-top: 20px; font-size: 14px; font-weight: bold; float: left;}
                .situacao { color: white; padding: 3px 8px; border-radius: 4px; font-weight: bold;}
                .fat {background: #3CB371;}
                .abe {background: #005eff;}
                .can {background: #B22222;}
            """)
        ]
    )
    response = HttpResponse(pdf, content_type='application/pdf')
    response['Content-Disposition'] = ('inline; filename="relatorio_pedidos.pdf"')
    return response

@login_required
def relatorio_produtos_vendidos(request):
    tipo = request.GET.get('tipo_v_p', 'resumido')
    dt_ini = parse_date_br(request.GET.get('dt_ini_v_p'))
    dt_fim = parse_date_br(request.GET.get('dt_fim_v_p'))
    grupo = request.GET.get('grupo')
    marca = request.GET.get('marca')
    vendedor = request.GET.get('vend')
    ordenacao = request.GET.get('ordenacao', 'valor')
    itens = PedidoProduto.objects.filter(pedido__empresa=request.user.empresa,pedido__situacao='Faturado').only('produto', 'quantidade', 'vl_unit', 'pedido')
    # FILTROS
    if dt_ini:itens = itens.filter(pedido__dt_fat__gte=inicio_dia(dt_ini))
    if dt_fim:itens = itens.filter(pedido__dt_fat__lt=inicio_dia(dt_fim + timedelta(days=1)))
    if grupo: itens = itens.filter(produto__grupo__codigo=grupo)
    if marca: itens = itens.filter(produto__marca__codigo=marca)
    if vendedor: itens = itens.filter(pedido__vendedor__codigo=vendedor)
    # AGRUPAMENTO
    produtos = (itens.values('produto__codigo','produto__desc_prod','produto__grupo__nome_grupo','produto__marca__nome_marca','produto__estoque_prod','produto__vl_compra')
        .annotate(qtd_vendida=Coalesce(Sum('quantidade'), Decimal('0.00')),total_pedidos=Count('pedido__codigo', distinct=True),
            total_vendido=Coalesce(Sum(F('quantidade') * F('vl_unit'), output_field=DecimalField()),Decimal('0.00')),
            total_compras=Coalesce(Sum(F('quantidade') * F('produto__vl_compra'), output_field=DecimalField()),Decimal('0.00')),
            valor_medio=Coalesce(Sum(F('quantidade') * F('vl_unit'), output_field=DecimalField()) / Count('id'),Decimal('0.00')),
        )
        .annotate(lucro=ExpressionWrapper(F('total_vendido') - F('total_compras'),output_field=DecimalField(max_digits=10, decimal_places=2)),
            margem_lucro=ExpressionWrapper(((F('total_vendido') - F('total_compras')) * Decimal('100.00')) /Coalesce(F('total_compras'), Decimal('1.00')),
                output_field=DecimalField(max_digits=10, decimal_places=2)
            )
        )
    )
    # ORDENAÇÃO
    if ordenacao == 'qtd': produtos = produtos.order_by('-qtd_vendida')
    elif ordenacao == 'descricao': produtos = produtos.order_by('produto__desc_prod')
    else: produtos = produtos.order_by('-total_vendido')
    # TOTAIS
    total_vendido = produtos.aggregate(total=Coalesce(Sum('total_vendido'),Decimal('0.00')))['total']
    total_compras = produtos.aggregate(total=Coalesce(Sum('total_compras'),Decimal('0.00')))['total']
    lucro_total = total_vendido - total_compras
    total_qtd = produtos.aggregate(total=Coalesce(Sum('qtd_vendida'), Decimal('0.00')))['total']
    total_produtos = produtos.count()
    produto_campeao = produtos.first()
    context = {'produtos': produtos, 'tipo': tipo, 'dt_ini': dt_ini, 'dt_fim': dt_fim, 'total_vendido': total_vendido, 'total_qtd': total_qtd, 'total_produtos': total_produtos,
        'produto_campeao': produto_campeao, 'total_compras': total_compras, 'lucro_total': lucro_total,
    }
    html_string = render_to_string('relatorios/vendas_produtos.html', context, request=request)
    pdf = HTML(string=html_string, base_url=request.build_absolute_uri('/')).write_pdf(
        stylesheets=[
            CSS(
                string="""
                    @page {
                        size: A4 landscape; margin: 10mm;
                        @bottom-right { content: "Página " counter(page) " de " counter(pages); font-size: 10px; font-weight: bold; }
                        @bottom-left { content: "By Allitec Sistemas"; font-size: 10px; font-weight: bold; font-style: italic; }
                    }
                    body {font-family: Arial, sans-serif; font-size: 10px; color: #222;}
                    h1 {text-align: center; margin-bottom: 2px;}
                    .subtitulo {margin-bottom: 20px; color: #666; font-weight: bold;}
                    .cards {width: 100%; margin-bottom: 20px;}
                    .card {width: 24%; display: inline-block; border: 1px solid #ccc; border-radius: 5px; padding: 10px; margin-right: 1%; vertical-align: top; box-sizing: border-box;}
                    .card-titulo {font-size: 11px; color: #666;}
                    .card-valor {font-size: 16px; font-weight: bold; margin-top: 5px;}
                    table {width: 100%; border-collapse: collapse;}
                    th {background: #f2f2f2;}
                    th, td {border: 1px solid #ccc; padding: 5px;}
                    .right {text-align: right;}
                    .center {text-align: center;}
                    .total-geral {margin-top: 20px; font-size: 14px; font-weight: bold; float: right;}
                    .total-produtos {margin-top: 20px; font-size: 14px; font-weight: bold; float: left;}
                """
            )
        ])
    response = HttpResponse(pdf, content_type='application/pdf')
    response['Content-Disposition'] = ('inline; filename="produtos_vendidos.pdf"')
    return response

@login_required
@permission_required('conferencias.relatorio_inventario_valorizado', raise_exception=True)
def relatorio_inventario_valorizado(request):
    empresa = request.user.empresa
    filial_codigo = request.GET.get('fil')
    estoque_codigo = request.GET.get('est')
    grupo_codigo = request.GET.get('grupo')
    tipo = request.GET.get('tipo', 'detalhado')
    if tipo not in ('resumido', 'detalhado'):
        tipo = 'detalhado'
    # ESTOQUES DA EMPRESA
    estoques_empresa = Estoque.objects.filter(empresa=empresa,filial__empresa=empresa)
    if filial_codigo:
        estoques_empresa = estoques_empresa.filter(filial__codigo=filial_codigo)
    if estoque_codigo:
        estoques_empresa = estoques_empresa.filter(codigo=estoque_codigo)
    # SALDOS
    saldos = SaldoEstoque.objects.filter(estoque__in=estoques_empresa,produto__empresa=empresa).select_related(
        'produto','produto__grupo','produto__unidProd','estoque','estoque__filial').order_by('produto__grupo__nome_grupo','produto__desc_prod'
    )
    if grupo_codigo:
        saldos = saldos.filter(produto__grupo__codigo=grupo_codigo)
    # PREPARAÇÃO DOS DADOS
    itens = []
    for saldo in saldos:
        produto = saldo.produto
        quantidade = saldo.quantidade or Decimal('0.000')
        custo = produto.vl_compra or Decimal('0.00')
        valor_total = quantidade * custo
        itens.append({
            'produto_id': produto.pk,'codigo': produto.codigo,'descricao': produto.desc_prod,'grupo': produto.grupo.nome_grupo if produto.grupo else 'Sem grupo',
            'grupo_id': produto.grupo_id,'unidade': str(produto.unidProd) if produto.unidProd else '-','quantidade': quantidade,'custo': custo,'valor_total': valor_total,
            'estoque': saldo.estoque.descricao,'estoque_codigo': saldo.estoque.codigo,'filial': saldo.estoque.filial.fantasia,'saldo_id': saldo.pk,
        })
    # MODO RESUMIDO
    # Agrupa produto independentemente do estoque
    if tipo == 'resumido':
        agrupados = {}
        for item in itens:
            chave = item['produto_id']
            if chave not in agrupados:
                agrupados[chave] = {'produto_id': item['produto_id'],'codigo': item['codigo'],'descricao': item['descricao'],'grupo': item['grupo'],'grupo_id': item['grupo_id'],
                    'unidade': item['unidade'],'quantidade': Decimal('0.000'),'custo': item['custo'],'valor_total': Decimal('0.00'),
                }
            agrupados[chave]['quantidade'] += item['quantidade']
            agrupados[chave]['valor_total'] += item['valor_total']
        itens_relatorio = list(agrupados.values())
        for item in itens_relatorio:
            if item['quantidade']:
                item['custo_medio'] = (item['valor_total'] / item['quantidade'])
            else:
                item['custo_medio'] = item['custo']
            item['custo'] = item['custo_medio']
    else:
        itens_relatorio = itens
    # TOTALIZAÇÃO POR GRUPO
    grupos_totais = {}
    for item in itens_relatorio:
        grupo_nome = item['grupo']
        if grupo_nome not in grupos_totais:
            grupos_totais[grupo_nome] = {'grupo': grupo_nome,'quantidade': Decimal('0.000'),'valor_total': Decimal('0.00'),}
        grupos_totais[grupo_nome]['quantidade'] += item['quantidade']
        grupos_totais[grupo_nome]['valor_total'] += item['valor_total']
    grupos_totais = sorted(grupos_totais.values(),key=lambda x: x['grupo'])
    # TOTAL GERAL
    total_quantidade = sum((item['quantidade'] for item in itens_relatorio),Decimal('0.000'))
    total_valor = sum((item['valor_total'] for item in itens_relatorio),Decimal('0.00'))
    # IDENTIFICAÇÃO DOS FILTROS
    filial_selecionada = None
    estoque_selecionado = None
    grupo_selecionado = None
    if filial_codigo:
        filial_selecionada = Filial.objects.filter(empresa=empresa,codigo=filial_codigo).first()
    if estoque_codigo:
        estoque_selecionado = Estoque.objects.filter(empresa=empresa,filial__empresa=empresa,codigo=estoque_codigo).first()
    if grupo_codigo:
        grupo_selecionado = Grupo.objects.filter(empresa=empresa,codigo=grupo_codigo).first()
    # CONTEXTO
    contexto = {
        'empresa': empresa,'itens': itens_relatorio,'grupos_totais': grupos_totais,'total_quantidade': total_quantidade,'total_valor': total_valor,'tipo': tipo,
        'filial_selecionada': filial_selecionada,'estoque_selecionado': estoque_selecionado,'grupo_selecionado': grupo_selecionado,'quantidade_produtos': len(itens_relatorio),
    }
    # PDF
    html_string = render_to_string('relatorios/inventario_valorizado.html',contexto,request=request)
    pdf = HTML(string=html_string,base_url=request.build_absolute_uri('/')).write_pdf(
        stylesheets=[
            CSS(string='''
                @page {size: A4 landscape;margin: 12mm;}
                body {font-family: Arial, sans-serif;font-size: 9px;}
            ''')
        ]
    )
    response = HttpResponse(pdf,content_type='application/pdf')
    response['Content-Disposition'] = 'inline; filename="inventario_valorizado.pdf"'
    return response

@login_required
@permission_required('produtos.relatorio_estoque_critico', raise_exception=True)
def relatorio_estoque_critico(request):
    empresa = request.user.empresa
    filial_codigo = request.GET.get('fil')
    estoque_codigo = request.GET.get('est')
    grupo_codigo = request.GET.get('grupo')
    # ESTOQUES DA EMPRESA
    estoques_empresa = Estoque.objects.filter(empresa=empresa,filial__empresa=empresa)
    if filial_codigo:
        estoques_empresa = estoques_empresa.filter(filial__codigo=filial_codigo)
    if estoque_codigo:
        estoques_empresa = estoques_empresa.filter(codigo=estoque_codigo)
    # SALDOS CRÍTICOS
    saldos = (
        SaldoEstoque.objects.filter(estoque__in=estoques_empresa,produto__empresa=empresa,estoque_minimo__gt=0,quantidade__lte=F('estoque_minimo'))
        .select_related('produto','produto__grupo','produto__unidProd','estoque','estoque__filial')
        .order_by('produto__grupo__nome_grupo','produto__desc_prod')
    )
    if grupo_codigo:
        saldos = saldos.filter(produto__grupo__codigo=grupo_codigo)
    # PREPARAÇÃO DOS DADOS
    itens = []
    total_reposicao = Decimal('0.000')
    total_valor_reposicao = Decimal('0.00')
    total_valor_atual = Decimal('0.00')
    for saldo in saldos:
        produto = saldo.produto
        quantidade = saldo.quantidade or Decimal('0.000')
        estoque_minimo = saldo.estoque_minimo or Decimal('0.000')
        custo = produto.vl_compra or Decimal('0.00')
        # QUANTIDADE SUGERIDA PARA REPOR
        reposicao = max(estoque_minimo - quantidade,Decimal('0.000'))
        valor_reposicao = reposicao * custo
        valor_atual = quantidade * custo
        item = {
            'produto_id': produto.pk,'codigo': produto.codigo,'descricao': produto.desc_prod,'grupo': (produto.grupo.nome_grupo if produto.grupo else 'Sem grupo'),
            'grupo_id': produto.grupo_id,'unidade': (str(produto.unidProd) if produto.unidProd else '-'),'quantidade': quantidade,'estoque_minimo': estoque_minimo,
            'reposicao': reposicao,'custo': custo,'valor_reposicao': valor_reposicao,'valor_atual': valor_atual,'estoque': saldo.estoque.descricao,
            'estoque_codigo': saldo.estoque.codigo,'filial': saldo.estoque.filial.fantasia,'filial_codigo': saldo.estoque.filial.codigo,'saldo_id': saldo.pk,
        }
        itens.append(item)
        total_reposicao += reposicao
        total_valor_reposicao += valor_reposicao
        total_valor_atual += valor_atual
    # TOTALIZAÇÃO POR GRUPO
    grupos_totais = {}
    for item in itens:
        grupo_id = item['grupo_id']
        grupo_nome = item['grupo']
        if grupo_id not in grupos_totais:
            grupos_totais[grupo_id] = {'grupo': grupo_nome,'quantidade_produtos': 0,'quantidade': Decimal('0.000'),'estoque_minimo': Decimal('0.000'),'reposicao': Decimal('0.000'),
                'valor_reposicao': Decimal('0.00'),'valor_atual': Decimal('0.00'),
            }
        grupo = grupos_totais[grupo_id]
        grupo['quantidade_produtos'] += 1
        grupo['quantidade'] += item['quantidade']
        grupo['estoque_minimo'] += item['estoque_minimo']
        grupo['reposicao'] += item['reposicao']
        grupo['valor_reposicao'] += item['valor_reposicao']
        grupo['valor_atual'] += item['valor_atual']
    grupos_totais = sorted(grupos_totais.values(), key=lambda x: x['grupo'])
    # IDENTIFICAÇÃO DOS FILTROS
    filial_selecionada = None
    estoque_selecionado = None
    grupo_selecionado = None
    if filial_codigo:
        filial_selecionada = Filial.objects.filter(empresa=empresa,codigo=filial_codigo).first()
    if estoque_codigo:
        estoque_selecionado = Estoque.objects.filter(empresa=empresa,filial__empresa=empresa,codigo=estoque_codigo).first()
    if grupo_codigo:
        grupo_selecionado = Grupo.objects.filter(empresa=empresa,codigo=grupo_codigo).first()
# CONTEXTO
    contexto = {'empresa': empresa,'itens': itens,'grupos_totais': grupos_totais,'quantidade_produtos': len(itens),'total_reposicao': total_reposicao,
        'total_valor_reposicao': total_valor_reposicao,'total_valor_atual': total_valor_atual,'filial_selecionada': filial_selecionada,'estoque_selecionado': estoque_selecionado,
        'grupo_selecionado': grupo_selecionado,
    }
    # PDF
    html_string = render_to_string('relatorios/estoque_critico.html',contexto,request=request)
    pdf = HTML(string=html_string,base_url=request.build_absolute_uri('/')).write_pdf(
        stylesheets=[
            CSS(string='''
                @page {size: A4 landscape;margin: 12mm;}
                body {font-family: Arial, sans-serif;font-size: 9px;}
            ''')
        ]
    )
    response = HttpResponse(pdf,content_type='application/pdf')
    response['Content-Disposition'] = ('inline; filename="estoque_critico.pdf"')
    return response


@login_required
@permission_required('produtos.relatorio_produtos_sem_movimentacao',raise_exception=True)
def relatorio_produtos_sem_movimentacao(request):
    empresa = request.user.empresa
    filial_codigo = request.GET.get('fil')
    estoque_codigo = request.GET.get('est')
    grupo_codigo = request.GET.get('grupo')
    # PERÍODO DE INATIVIDADE
    periodos_validos = [30, 60, 90, 180, 365]
    try: dias = int(request.GET.get('dias', 90))
    except (TypeError, ValueError): dias = 90
    if dias not in periodos_validos: dias = 90
    data_limite = timezone.now() - timedelta(days=dias)
    agora = timezone.now()
    # ESTOQUES DA EMPRESA
    estoques_empresa = Estoque.objects.filter(empresa=empresa,filial__empresa=empresa)
    if filial_codigo: estoques_empresa = estoques_empresa.filter(filial__codigo=filial_codigo)
    if estoque_codigo: estoques_empresa = estoques_empresa.filter(codigo=estoque_codigo)
    # SUBQUERY: DATA DA ÚLTIMA MOVIMENTAÇÃO
    ultima_movimentacao = MovimentoEstoque.objects.filter(produto_id=OuterRef('produto_id'),estoque_id=OuterRef('estoque_id'),estoque__empresa=empresa,produto__empresa=empresa).order_by('-data_hora')
    # SUBQUERY: TIPO DA ÚLTIMA MOVIMENTAÇÃO
    tipo_ultima_movimentacao = ultima_movimentacao.values('tipo')[:1]
    # SUBQUERY: DATA/HORA
    data_ultima_movimentacao = ultima_movimentacao.values('data_hora')[:1]
    # SALDOS DOS PRODUTOS
    saldos = (SaldoEstoque.objects.filter(estoque__in=estoques_empresa,produto__empresa=empresa).select_related('produto','produto__grupo','produto__unidProd','estoque','estoque__filial')
        .annotate(ultima_movimentacao=Subquery(data_ultima_movimentacao),tipo_ultima_movimentacao=Subquery(tipo_ultima_movimentacao))
    )
    # FILTRO POR GRUPO
    if grupo_codigo:
        saldos = saldos.filter(produto__grupo__codigo=grupo_codigo)
    # PRODUTOS SEM MOVIMENTAÇÃO NO PERÍODO
    saldos = saldos.filter(Q(ultima_movimentacao__lt=data_limite) | Q(ultima_movimentacao__isnull=True)).order_by('produto__grupo__nome_grupo','produto__desc_prod')
    # PREPARAÇÃO DOS DADOS
    itens = []
    total_quantidade = Decimal('0.000')
    total_valor_parado = Decimal('0.00')
    quantidade_nunca_movimentados = 0
    quantidade_sem_movimentacao = 0
    for saldo in saldos:
        produto = saldo.produto
        quantidade = saldo.quantidade or Decimal('0.000')
        custo = produto.vl_compra or Decimal('0.00')
        valor_total = quantidade * custo
        ultima = saldo.ultima_movimentacao
        if ultima:
            dias_sem_movimentacao = max((agora - ultima).days,0)
            situacao = 'SEM MOVIMENTAÇÃO NO PERÍODO'
            quantidade_sem_movimentacao += 1
        else:
            dias_sem_movimentacao = None
            situacao = 'NUNCA MOVIMENTADO'
            quantidade_nunca_movimentados += 1
        item = {'produto_id': produto.pk,'codigo': produto.codigo,'descricao': produto.desc_prod,'grupo': (produto.grupo.nome_grupo if produto.grupo else 'Sem grupo'),
            'grupo_id': produto.grupo_id,'unidade': (str(produto.unidProd) if produto.unidProd else '-'),'quantidade': quantidade,'custo': custo,'valor_total': valor_total,
            'ultima_movimentacao': ultima,'tipo_ultima_movimentacao': (saldo.tipo_ultima_movimentacao or '-'),'dias_sem_movimentacao': dias_sem_movimentacao,'situacao': situacao,
            'estoque': saldo.estoque.descricao,'estoque_codigo': saldo.estoque.codigo,'filial': saldo.estoque.filial.fantasia,'filial_codigo': saldo.estoque.filial.codigo,
            'saldo_id': saldo.pk,
        }
        itens.append(item)
        total_quantidade += quantidade
        total_valor_parado += valor_total
    # TOTALIZAÇÃO POR GRUPO
    grupos_totais = {}
    for item in itens:
        grupo_id = item['grupo_id']
        grupo_nome = item['grupo']
        if grupo_id not in grupos_totais: grupos_totais[grupo_id] = {'grupo': grupo_nome,'quantidade_produtos': 0,'quantidade': Decimal('0.000'),'valor_total': Decimal('0.00'),}
        grupo = grupos_totais[grupo_id]
        grupo['quantidade_produtos'] += 1
        grupo['quantidade'] += item['quantidade']
        grupo['valor_total'] += item['valor_total']
    grupos_totais = sorted(grupos_totais.values(),key=lambda x: x['grupo'])
    # IDENTIFICAÇÃO DOS FILTROS
    filial_selecionada = None
    estoque_selecionado = None
    grupo_selecionado = None
    if filial_codigo: filial_selecionada = Filial.objects.filter(empresa=empresa,codigo=filial_codigo).first()
    if estoque_codigo: estoque_selecionado = Estoque.objects.filter(empresa=empresa,filial__empresa=empresa,codigo=estoque_codigo).first()
    if grupo_codigo: grupo_selecionado = Grupo.objects.filter(empresa=empresa,codigo=grupo_codigo).first()
    # CONTEXTO
    contexto = {'empresa': empresa,'itens': itens,'grupos_totais': grupos_totais,'dias': dias,'data_limite': data_limite,'quantidade_produtos': len(itens),
        'quantidade_nunca_movimentados': (quantidade_nunca_movimentados),'quantidade_sem_movimentacao': (quantidade_sem_movimentacao),'total_quantidade': total_quantidade,
        'total_valor_parado': total_valor_parado,'filial_selecionada': filial_selecionada,'estoque_selecionado': estoque_selecionado,'grupo_selecionado': grupo_selecionado,
    }
    # GERAÇÃO DO PDF
    html_string = render_to_string('relatorios/produtos_sem_movimentacao.html',contexto,request=request)
    pdf = HTML(string=html_string,base_url=request.build_absolute_uri('/')).write_pdf(
        stylesheets=[
            CSS(string='''
                @page {size: A4 landscape;margin: 12mm;}
                body {font-family: Arial, sans-serif;font-size: 9px;}
            ''')
        ]
    )
    response = HttpResponse(pdf,content_type='application/pdf')
    response['Content-Disposition'] = ('inline; filename="produtos_sem_movimentacao.pdf"')
    return response

@login_required
@permission_required('produtos.relatorio_movimentacoes_estoque', raise_exception=True)
def relatorio_movimentacoes_estoque(request):
    empresa = request.user.empresa
    # FILTROS
    dt_ini = request.GET.get('dt_ini', '').strip()
    dt_fim = request.GET.get('dt_fim', '').strip()
    filial_codigo = request.GET.get('fil', '').strip()
    estoque_codigo = request.GET.get('estoque', '').strip()
    tipos_selecionados = request.GET.getlist('tipo')
    produto = request.GET.get('produto', '').strip()
    # TRATAMENTO DAS DATAS
    # Aceita dd/mm/aaaa e aaaa-mm-dd
    def converter_data(valor):
        if not valor: return None
        data = parse_date_br(valor)
        if data: return data
        try: return datetime.strptime(valor, '%Y-%m-%d').date()
        except (ValueError, TypeError): return None
    data_inicial = converter_data(dt_ini)
    data_final = converter_data(dt_fim)
    # TIPOS DE MOVIMENTAÇÃO
    tipos_validos = dict(MovimentoEstoque._meta.get_field('tipo').choices)
    # Mantém somente os tipos válidos
    tipos_selecionados = [tipo for tipo in tipos_selecionados if tipo in tipos_validos]
    # CONSULTA BASE
    movimentacoes = (MovimentoEstoque.objects.filter(estoque__empresa=empresa).select_related('estoque','estoque__filial','produto','usuario',))
    # DATA INICIAL
    if dt_ini:
        if data_inicial: movimentacoes = movimentacoes.filter(data_hora__gte=inicio_dia(data_inicial))
        else: movimentacoes = movimentacoes.none()
    # DATA FINAL
    # Início do dia seguinte como limite exclusivo
    if dt_fim:
        if data_final: movimentacoes = movimentacoes.filter(data_hora__lt=inicio_dia(data_final + timedelta(days=1)))
        else: movimentacoes = movimentacoes.none()
    # FILIAL
    # O filtro recebe o código, não o PK
    filial_selecionada = None
    if filial_codigo:
        filial_selecionada = Filial.objects.filter(empresa=empresa,codigo=filial_codigo).first()
        if filial_selecionada: movimentacoes = movimentacoes.filter(estoque__filial__codigo=filial_codigo)
        else: movimentacoes = movimentacoes.none()
    # ESTOQUE
    # O filtro recebe o código do estoque
    estoque_selecionado = None
    if estoque_codigo:
        estoque_selecionado = Estoque.objects.filter(empresa=empresa,codigo=estoque_codigo).first()
        if estoque_selecionado: movimentacoes = movimentacoes.filter(estoque__codigo=estoque_codigo)
        else: movimentacoes = movimentacoes.none()
    # TIPOS DE MOVIMENTAÇÃO (MULTIPLOS)
    # Quando nenhum tipo é enviado, considera todos
    if tipos_selecionados: movimentacoes = movimentacoes.filter(tipo__in=tipos_selecionados)
    # PRODUTO
    if produto: movimentacoes = movimentacoes.filter(Q(produto__codigo__icontains=produto) | Q(produto__desc_prod__icontains=produto))
    # ORDENAÇÃO
    movimentacoes = movimentacoes.order_by('data_hora','pk')
    # RESUMO
    resumo = movimentacoes.aggregate(total_movimentacoes=Count('pk'),total_entradas=Sum('quantidade',filter=Q(tipo='ENTRADA')),total_saidas=Sum('quantidade',filter=Q(tipo='SAIDA')),
        total_ajustes=Sum('quantidade',filter=Q(tipo='AJUSTE')),total_transferencias=Sum('quantidade',filter=Q(tipo='TRANSFERENCIA')),
    )
    resumo['total_entradas'] = (resumo['total_entradas'] or Decimal('0'))
    resumo['total_saidas'] = (resumo['total_saidas'] or Decimal('0'))
    resumo['total_ajustes'] = (resumo['total_ajustes'] or Decimal('0'))
    resumo['total_transferencias'] = (resumo['total_transferencias'] or Decimal('0'))
    # DESCRIÇÃO DOS FILTROS
    descricao_filial = 'Todas as filiais'
    if filial_selecionada: descricao_filial = (f'{filial_selecionada.codigo} - {filial_selecionada.fantasia}')
    descricao_estoque = 'Todos os estoques'
    if estoque_selecionado: descricao_estoque = (f'{estoque_selecionado.codigo} - {estoque_selecionado.descricao}')
    # DESCRIÇÃO DOS TIPOS SELECIONADOS
    if tipos_selecionados: descricao_tipo = ', '.join(tipos_validos[tipo] for tipo in tipos_selecionados)
    else: descricao_tipo = 'Todos os tipos'
    # MATERIALIZA OS REGISTROS
    movimentacoes = list(movimentacoes)
    # CONTEXTO
    context = {
        'empresa': empresa,'movimentacoes': movimentacoes,'resumo': resumo,'data_inicial': data_inicial,'data_final': data_final,'descricao_filial': descricao_filial,
        'descricao_estoque': descricao_estoque,'descricao_tipo': descricao_tipo,'tipos_selecionados': tipos_selecionados,'produto_filtro': produto,
        'data_emissao': timezone.localtime(timezone.now()),
    }
    # GERAÇÃO DO PDF
    html_string = render_to_string('relatorios/movimentacoes_estoque.html',context,request=request)
    css = CSS(string='''
        @page {
            size: A4 landscape;margin: 10mm 8mm 12mm 8mm;
            @bottom-right {content: "Página " counter(page) " de " counter(pages);font-size: 8px;color: #666;}
        }
        body {font-family: Arial, Helvetica, sans-serif;font-size: 9px;color: #222;}
        thead {display: table-header-group;}
        tr {page-break-inside: avoid;}
    ''')
    pdf = HTML(string=html_string,base_url=request.build_absolute_uri('/')).write_pdf(stylesheets=[css])
    response = HttpResponse(pdf,content_type='application/pdf')
    response['Content-Disposition'] = ('inline; filename="relatorio_movimentacoes_estoque.pdf"')
    return response

@login_required
@permission_required('produtos.relatorio_sugestao_compras', raise_exception=True)
def relatorio_sugestao_compras(request):
    empresa = request.user.empresa
    # PARÂMETROS DA ANÁLISE
    DIAS_HISTORICO = 90
    DIAS_COBERTURA = 30
    DIAS_SEGURANCA = 7
    DIAS_PROJECAO = DIAS_COBERTURA + DIAS_SEGURANCA
    ZERO = Decimal('0.000')
    ZERO_DINHEIRO = Decimal('0.00')
    PRECISAO_QTD = Decimal('0.001')
    hoje = timezone.localdate()
    data_inicio = hoje - timedelta(days=DIAS_HISTORICO - 1)
    data_fim_exclusiva = hoje + timedelta(days=1)
    # FILTROS
    filial_codigo = request.GET.get('fil', '').strip()
    estoque_codigo = request.GET.get('est', '').strip()
    grupo_codigo = request.GET.get('grupo', '').strip()
    # Estoques pertencentes exclusivamente à empresa
    estoques_empresa = Estoque.objects.filter(empresa=empresa,filial__empresa=empresa)
    if filial_codigo: estoques_empresa = estoques_empresa.filter(filial__codigo=filial_codigo)
    if estoque_codigo: estoques_empresa = estoques_empresa.filter(codigo=estoque_codigo)
    # Filiais que participam da análise
    filiais_ids = list(estoques_empresa.values_list('filial_id', flat=True).distinct())
    # 1. CONSULTA DOS SALDOS DE ESTOQUE
    saldos = (SaldoEstoque.objects.filter(estoque__in=estoques_empresa,produto__empresa=empresa).select_related('produto','produto__grupo','produto__unidProd','estoque','estoque__filial'))
    if grupo_codigo: saldos = saldos.filter(produto__grupo__codigo=grupo_codigo)
    # Agrupa os estoques por produto e filial. Evita duplicar a demanda de vendas quando uma filial possui mais de um estoque.
    saldos_por_produto = {}
    for saldo in saldos:
        produto = saldo.produto
        filial = saldo.estoque.filial
        chave = (produto.pk, filial.pk)
        if chave not in saldos_por_produto: saldos_por_produto[chave] = {'produto': produto,'filial': filial,'quantidade': ZERO,'estoques': [],}
        registro = saldos_por_produto[chave]
        registro['quantidade'] += (saldo.quantidade or ZERO)
        registro['estoques'].append(saldo.estoque.descricao)
    # 2. HISTÓRICO DE VENDAS DOS ÚLTIMOS 90 DIAS
    vendas = PedidoProduto.objects.filter(pedido__empresa=empresa,pedido__situacao='Faturado',pedido__dt_fat__gte=inicio_dia(data_inicio),pedido__dt_fat__lt=inicio_dia(data_fim_exclusiva),
        pedido__vinc_fil__empresa=empresa,produto__empresa=empresa,pedido__vinc_fil_id__in=filiais_ids,
    )
    if grupo_codigo: vendas = vendas.filter(produto__grupo__codigo=grupo_codigo)
    vendas_agrupadas = (vendas.values('produto_id','pedido__vinc_fil_id').annotate(quantidade_vendida=Sum('quantidade'),total_pedidos=Count('pedido_id',distinct=True)))
    vendas_por_produto = {}
    for venda in vendas_agrupadas:
        chave = (venda['produto_id'],venda['pedido__vinc_fil_id'])
        vendas_por_produto[chave] = {'quantidade': (venda['quantidade_vendida'] or ZERO),'pedidos': venda['total_pedidos'] or 0,}
    # 3. COMPLEMENTA PRODUTOS SEM REGISTRO DE SALDO
    # Um produto vendido pode ainda não possuir registro de SaldoEstoque. Nesse caso, seu saldo será zero.
    todas_chaves = (set(saldos_por_produto.keys()) | set(vendas_por_produto.keys()))
    produto_ids = {chave[0] for chave in todas_chaves}
    filial_ids = {chave[1] for chave in todas_chaves}
    produtos = Produto.objects.filter(empresa=empresa,pk__in=produto_ids).select_related('grupo','unidProd')
    produtos_map = {produto.pk: produto for produto in produtos}
    filiais_map = {filial.pk: filial for filial in Filial.objects.filter(empresa=empresa,pk__in=filial_ids)}
    # 4. CÁLCULO DA SUGESTÃO DE COMPRAS
    itens = []
    total_vendido = ZERO
    total_sugerido = ZERO
    total_investimento = ZERO_DINHEIRO
    produtos_comprar = 0
    produtos_urgentes = 0
    produtos_sem_historico = 0
    for chave in todas_chaves:
        produto_id, filial_id = chave
        produto = (produtos_map.get(produto_id))
        filial = (filiais_map.get(filial_id))
        if not produto or not filial: continue
        saldo_info = saldos_por_produto.get(chave, {})
        venda_info = vendas_por_produto.get(chave, {})
        estoque_atual = (saldo_info.get('quantidade', ZERO))
        quantidade_vendida = (venda_info.get('quantidade', ZERO))
        total_pedidos = (venda_info.get('pedidos', 0))
        # Média diária de vendas
        media_diaria = (quantidade_vendida / Decimal(DIAS_HISTORICO))
        # Projeção de consumo para 37 dias
        estoque_ideal = (media_diaria * Decimal(DIAS_PROJECAO)).quantize(PRECISAO_QTD)
        # Quantidade necessária para comprar
        quantidade_sugerida = max(estoque_ideal - estoque_atual, ZERO).quantize(PRECISAO_QTD)
        # Cobertura atual do estoque em dias
        if media_diaria > ZERO:
            dias_cobertura = (estoque_atual / media_diaria)
            dias_cobertura = round(dias_cobertura, 1)
        else: dias_cobertura = None
        # Custo de aquisição
        custo = (produto.vl_compra or ZERO_DINHEIRO)
        valor_sugerido = (quantidade_sugerida * custo).quantize(Decimal('0.01'))
        # CLASSIFICAÇÃO
        if quantidade_vendida <= ZERO:
            situacao = 'SEM_HISTORICO'
            prioridade = 3
            produtos_sem_historico += 1
        elif quantidade_sugerida <= ZERO:
            situacao = 'ESTOQUE_SUFICIENTE'
            prioridade = 2
        elif dias_cobertura is not None and dias_cobertura <= DIAS_SEGURANCA:
            situacao = 'URGENTE'
            prioridade = 0
            produtos_urgentes += 1
            produtos_comprar += 1
        else:
            situacao = 'COMPRAR'
            prioridade = 1
            produtos_comprar += 1
        # Acumuladores
        total_vendido += quantidade_vendida
        total_sugerido += quantidade_sugerida
        total_investimento += valor_sugerido
        itens.append({'produto_id': produto.pk,'codigo': produto.codigo,'descricao': produto.desc_prod,'grupo': (produto.grupo.nome_grupo if produto.grupo else 'Sem grupo'),'grupo_id': produto.grupo_id,
            'unidade': (str(produto.unidProd) if produto.unidProd else '-'),'filial': filial.fantasia,'filial_codigo': filial.codigo,'estoques': saldo_info.get('estoques', []),'estoque_atual': estoque_atual,
            'quantidade_vendida': quantidade_vendida,'total_pedidos': total_pedidos,'media_diaria': round(media_diaria, 3),'dias_cobertura': dias_cobertura,'estoque_ideal': estoque_ideal,
            'quantidade_sugerida': quantidade_sugerida,'custo': custo,'valor_sugerido': valor_sugerido,'situacao': situacao,'prioridade': prioridade,
        })
    # 5. ORDENAÇÃO POR PRIORIDADE
    itens.sort(key=lambda item: (item['prioridade'],item['dias_cobertura'] if item['dias_cobertura'] is not None else Decimal('999999'),-item['quantidade_sugerida']))
    # 6. TOTAIS
    contexto = {'empresa': empresa,'itens': itens,'data_inicio': data_inicio,'data_fim': hoje,'dias_historico': DIAS_HISTORICO,'dias_cobertura': DIAS_COBERTURA,'dias_seguranca': DIAS_SEGURANCA,
        'dias_projecao': DIAS_PROJECAO,'total_produtos': len(itens),'produtos_comprar': produtos_comprar,'produtos_urgentes': produtos_urgentes,'produtos_sem_historico': produtos_sem_historico,
        'total_vendido': total_vendido,'total_sugerido': total_sugerido,'total_investimento': total_investimento,'filial_codigo': filial_codigo,'estoque_codigo': estoque_codigo,'grupo_codigo': grupo_codigo,
        'emitido_em': timezone.localtime(timezone.now()),'emitido_por': request.user,
    }
    # 7. IDENTIFICAÇÃO DOS FILTROS
    contexto['filial_selecionada'] = (Filial.objects.filter(empresa=empresa,codigo=filial_codigo).first() if filial_codigo else None)
    contexto['estoque_selecionado'] = (Estoque.objects.filter(empresa=empresa,codigo=estoque_codigo).first() if estoque_codigo else None)
    contexto['grupo_selecionado'] = (Grupo.objects.filter(empresa=empresa,codigo=grupo_codigo).first() if grupo_codigo else None)
    # 8. GERAÇÃO DO PDF
    html_string = render_to_string('relatorios/sugestao_compras.html',contexto,request=request)
    pdf = HTML(string=html_string,base_url=request.build_absolute_uri('/')).write_pdf(stylesheets=[CSS(string='''
        @page {
            size: A4 landscape;margin: 12mm;
            @bottom-right {content: "Página " counter(page) " de " counter(pages);font-size: 8px;color: #666;}
            @bottom-left {content: "By Allitec Sistemas";font-size: 8px;font-weight: bold;}
        }
        body {font-family: Arial, sans-serif;font-size: 9px;color: #222;}
        thead {display: table-header-group;}
        tr {page-break-inside: avoid;}
        ''')]
    )
    response = HttpResponse(pdf,content_type='application/pdf')
    response['Content-Disposition'] = ('inline; filename="sugestao_compras.pdf"')
    return response