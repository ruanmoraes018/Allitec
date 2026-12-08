from django.contrib.auth.decorators import login_required, permission_required
from django.db import transaction
from django.db.models import Count
from collections import defaultdict
from django.http import JsonResponse, HttpResponse
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages
from django.utils import timezone
from django.core.paginator import Paginator
from produtos.models import Produto, SaldoEstoque, CodigoProduto
from produtos.services import obter_saldo, ajustar_estoque
from estoques.models import Estoque
from .models import ConferenciaEstoque, ItemConferencia, LeituraConferencia, AjusteConferencia
from .forms import AberturaConferenciaForm
from django.views.decorators.http import require_POST, require_GET
from decimal import Decimal, InvalidOperation
from django.utils.timezone import localtime, now
from weasyprint import HTML
import logging
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill, Alignment
import io
from openpyxl import load_workbook
import xlrd
logger = logging.getLogger(__name__)

@login_required
@permission_required('conferencias.view_conferenciaestoque', raise_exception=True)
def baixar_matriz_conferencia(request, codigo):
    empresa = request.user.empresa
    conferencia = get_object_or_404(ConferenciaEstoque.objects.prefetch_related('itens__produto'),empresa=empresa,codigo=codigo)
    wb = Workbook()
    ws = wb.active
    ws.title = 'Contagem'
    # Cabeçalho
    ws.append(['Código', 'Quantidade'])
    # Estilo do cabeçalho
    for cell in ws[1]:
        cell.font = Font(bold=True, color='FFFFFF')
        cell.fill = PatternFill(fill_type='solid',fgColor='1F4E78')
        cell.alignment = Alignment(horizontal='center')
    # Produtos da conferência
    itens = conferencia.itens.select_related('produto').order_by('produto__codigo')
    for item in itens:
        ws.append([str(item.produto.codigo),None])
    # Ajuste de largura
    ws.column_dimensions['A'].width = 20
    ws.column_dimensions['B'].width = 20
    ws.freeze_panes = 'A2'
    ws.auto_filter.ref = ws.dimensions
    # Geração em memória
    arquivo = io.BytesIO()
    wb.save(arquivo)
    arquivo.seek(0)
    response = HttpResponse(arquivo.getvalue(),content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response['Content-Disposition'] = (f'attachment; filename="matriz_conferencia_{conferencia.codigo}.xlsx"')
    return response

@login_required
@permission_required('conferencias.change_conferenciaestoque', raise_exception=True)
def importar_matriz_conferencia(request, codigo):
    if request.method != 'POST':
        return redirect('lista-conferencias')
    empresa = request.user.empresa
    conferencia = get_object_or_404(ConferenciaEstoque.objects.select_related('empresa'),empresa=empresa,codigo=codigo)
    if conferencia.situacao != ConferenciaEstoque.EM_ANDAMENTO:
        messages.error(request,'A importação só pode ser realizada durante a contagem.')
        return redirect('att-conferencia', codigo=codigo)
    arquivo = request.FILES.get('arquivo')
    if not arquivo:
        messages.error(request, 'Selecione uma planilha XLSX.')
        return redirect('att-conferencia', codigo=codigo)
    extensao = arquivo.name.lower().rsplit('.', 1)[-1]
    if extensao not in ('xlsx', 'xls'):
        messages.error(request,'O arquivo precisa estar no formato XLS ou XLSX.')
        return redirect('att-conferencia', codigo=codigo)
    try:
        if extensao == 'xlsx':
            wb = load_workbook(arquivo,read_only=True,data_only=True)
            ws = wb.active
            linhas = list(ws.iter_rows(values_only=True))
            wb.close()
        else:
            wb = xlrd.open_workbook(file_contents=arquivo.read())
            ws = wb.sheet_by_index(0)
            linhas = [ws.row_values(i) for i in range(ws.nrows)]
    except Exception:
        messages.error(request,'Não foi possível ler a planilha. Verifique se o arquivo não está corrompido.')
        return redirect('att-conferencia', codigo=codigo)
    if not linhas or len(linhas) < 2:
        messages.error(request, 'A planilha não possui dados para importar.')
        return redirect('att-conferencia', codigo=codigo)
    # Verifica o cabeçalho
    cabecalho = [str(valor).strip().lower() if valor is not None else '' for valor in linhas[0]]
    if 'código' in cabecalho:
        indice_codigo = cabecalho.index('código')
    elif 'codigo' in cabecalho:
        indice_codigo = cabecalho.index('codigo')
    else:
        messages.error(request, 'Coluna Código não encontrada.')
        return redirect('att-conferencia', codigo=codigo)
    if 'quantidade' not in cabecalho:
        messages.error(request, 'Coluna Quantidade não encontrada.')
        return redirect('att-conferencia', codigo=codigo)
    indice_quantidade = cabecalho.index('quantidade')
    # Produtos da empresa
    produtos = Produto.objects.filter(empresa=empresa).only('id','codigo','empresa_id')
    mapa_codigo = {}
    # Códigos principais
    for produto in produtos:
        if produto.codigo is not None:
            mapa_codigo[str(produto.codigo).strip()] = produto.id
    # Códigos alternativos / barras
    codigos_alternativos = CodigoProduto.objects.filter(empresa=empresa).select_related('produto').only('codigo','produto_id')
    for codigo_produto in codigos_alternativos:
        mapa_codigo.setdefault(str(codigo_produto.codigo).strip(),codigo_produto.produto_id)
    # Itens pertencentes à conferência
    itens = ItemConferencia.objects.filter(conferencia=conferencia).select_related('produto')
    mapa_itens = {item.produto_id: item for item in itens}
    importados = 0
    ignorados = 0
    erros = []
    atualizacoes = []
    ajustes = []

    # Códigos não identificados
    codigos_nao_identificados = defaultdict(lambda: {
        'quantidade': Decimal('0'),
        'linhas': []
    })
    # Processa planilha
    for numero_linha, linha in enumerate(linhas[1:], start=2):
        if len(linha) <= max(indice_codigo, indice_quantidade):
            ignorados += 1
            continue
        valor_codigo = linha[indice_codigo]
        valor_quantidade = linha[indice_quantidade]
        if valor_codigo is None or str(valor_codigo).strip() == '':
            ignorados += 1
            continue
        if valor_quantidade is None or str(valor_quantidade).strip() == '':
            ignorados += 1
            continue
        codigo_lido = str(valor_codigo).strip()
        # Excel pode armazenar códigos numéricos como float
        if isinstance(valor_codigo, float) and valor_codigo.is_integer():
            codigo_lido = str(int(valor_codigo))
        produto_id = mapa_codigo.get(codigo_lido)
        if not produto_id:
            try:
                quantidade_nao_identificada = Decimal(str(valor_quantidade).strip().replace(',', '.'))
                if quantidade_nao_identificada.is_finite():
                    codigos_nao_identificados[codigo_lido]['quantidade'] += quantidade_nao_identificada
                    codigos_nao_identificados[codigo_lido]['linhas'].append(numero_linha)
            except (InvalidOperation, ValueError):
                codigos_nao_identificados[codigo_lido]['quantidade'] = None
                codigos_nao_identificados[codigo_lido]['linhas'].append(numero_linha)
            continue
        item = mapa_itens.get(produto_id)
        if not item:
            erros.append(f'Linha {numero_linha}: produto {codigo_lido} não pertence à conferência.')
            continue
        try:
            quantidade = Decimal(str(valor_quantidade).strip().replace(',', '.'))
        except (InvalidOperation, ValueError):
            erros.append(f'Linha {numero_linha}: quantidade inválida.')
            continue
        if not quantidade.is_finite() or quantidade < 0:
            erros.append(f'Linha {numero_linha}: quantidade inválida ou negativa.')
            continue
        if quantidade.as_tuple().exponent < -3:
            erros.append(f'Linha {numero_linha}: quantidade com mais de 3 casas decimais.')
            continue
        if quantidade > Decimal('999999999999.999'):
            erros.append(f'Linha {numero_linha}: quantidade acima do limite permitido.')
            continue
        # Se já estava contado e a quantidade mudou, registra o ajuste
        if (item.status_contagem == ItemConferencia.CONTADO and item.quantidade_contada != quantidade):
            ajustes.append(AjusteConferencia(item=item,quantidade_anterior=item.quantidade_contada,quantidade_nova=quantidade,motivo='Alteração da contagem via importação XLSX.',usuario=request.user))
        item.quantidade_contada = quantidade
        item.status_contagem = ItemConferencia.CONTADO
        item.usuario_contagem = request.user
        item.data_contagem = timezone.now()
        # Retira informações de produto não localizado
        item.motivo_nao_localizado = ''
        item.observacao_nao_localizado = ''
        item.data_atualizacao = timezone.now()
        atualizacoes.append(item)
        importados += 1
    # Persistência
    try:
        with transaction.atomic():
            # Revalida o estado da conferência durante a transação
            conferencia_locked = ConferenciaEstoque.objects.select_for_update().get(pk=conferencia.pk,empresa=empresa)
            if conferencia_locked.situacao != ConferenciaEstoque.EM_ANDAMENTO:
                messages.error(request,'A conferência não está mais em andamento.')
                return redirect('att-conferencia', codigo=codigo)
            if atualizacoes:
                ItemConferencia.objects.bulk_update(atualizacoes,
                    ['quantidade_contada','status_contagem','usuario_contagem','data_contagem','motivo_nao_localizado','observacao_nao_localizado','data_atualizacao',]
                )
            if ajustes:
                AjusteConferencia.objects.bulk_create(ajustes)
    except Exception:
        messages.error(request,'Ocorreu um erro ao salvar as quantidades importadas.')
        return redirect('att-conferencia', codigo=codigo)
    messages.success(request,f'{importados} item(ns) importado(s) com sucesso. {ignorados} linha(s) ignorada(s).')
    if erros:
        for erro in erros[:10]:
            messages.warning(request, erro)
        if len(erros) > 10:
            messages.warning(request,f'Existem mais {len(erros) - 10} erro(s) não exibidos.')
    if codigos_nao_identificados:
        lista_nao_identificados = []
        for codigo_lido, dados in codigos_nao_identificados.items():
            lista_nao_identificados.append({
                'codigo': codigo_lido,'quantidade': (str(dados['quantidade']) if dados['quantidade'] is not None else 'Quantidade inválida'),'linhas': ', '.join(map(str, dados['linhas']))
            })
        request.session[f'conferencia_codigos_nao_identificados_{codigo}'] = lista_nao_identificados
    return redirect('att-conferencia', codigo=codigo)

@login_required
@permission_required('conferencias.view_conferenciaestoque', raise_exception=True)
def lista_conferencias(request):
    empresa = request.user.empresa
    conferencias = (ConferenciaEstoque.objects.filter(empresa=empresa)
        .select_related('estoque','estoque__filial','responsavel','aprovado_por',).annotate(total_itens=Count('itens')).order_by('codigo')
    )
    # Filtro por código, estoque, filial ou responsável
    tp = request.GET.get('tp', 'cod')
    busca = request.GET.get('s', '').strip()
    if busca:
        if tp == 'cod':
            if busca.isdigit():
                conferencias = conferencias.filter(codigo=int(busca))
            else:
                conferencias = conferencias.none()
        elif tp == 'estoque':
            conferencias = conferencias.filter(estoque__descricao__icontains=busca)
        elif tp == 'filial':
            conferencias = conferencias.filter(estoque__filial__fantasia__icontains=busca)
        elif tp == 'responsavel':
            conferencias = conferencias.filter(responsavel__username__icontains=busca)
    # Filtro por situação
    situacao = request.GET.get('sit', 'Todas')
    if situacao != 'Todas':
        conferencias = conferencias.filter(situacao=situacao)
    # Filtro por tipo
    tipo = request.GET.get('tipo', 'Todas')
    if tipo != 'Todas':
        conferencias = conferencias.filter(tipo=tipo)
    # Filtro por período
    if request.GET.get('p_dt') == 'Sim':
        from datetime import datetime, time
        from django.utils import timezone
        data_inicio = request.GET.get('dt_ini')
        data_fim = request.GET.get('dt_fim')
        try:
            if data_inicio:
                inicio = datetime.strptime(data_inicio, '%d/%m/%Y').date()
                inicio = timezone.make_aware(datetime.combine(inicio, time.min))
                conferencias = conferencias.filter(data_abertura__gte=inicio)
            if data_fim:
                fim = datetime.strptime(data_fim, '%d/%m/%Y').date()
                fim = timezone.make_aware(datetime.combine(fim, time.max))
                conferencias = conferencias.filter(data_abertura__lte=fim)
        except ValueError:
            pass
    # Paginação
    quantidade = request.GET.get('reg', '10')
    if quantidade == 'todos':
        quantidade = max(conferencias.count(), 1)
    else:
        try:
            quantidade = int(quantidade)
            if quantidade not in [10, 20, 30, 40, 50]:
                quantidade = 10
        except (ValueError, TypeError):
            quantidade = 10
    paginator = Paginator(conferencias, quantidade)
    pagina = request.GET.get('page', 1)
    conferencias = paginator.get_page(pagina)
    return render(request,'conferencias/lista.html',{'conferencias': conferencias,})

@login_required
@permission_required('conferencias.view_conferenciaestoque', raise_exception=True)
def lista_conferencias_ajax(request):
    empresa = request.user.empresa
    conferencias = (ConferenciaEstoque.objects.filter(empresa=empresa).select_related('estoque', 'estoque__filial', 'responsavel', 'aprovado_por').order_by('-data_abertura'))
    # Quando informado, retorna só a conferência pedida, com os dados da revisão.
    conferencia_id = request.GET.get('id', '').strip()
    if conferencia_id:
        if not conferencia_id.isdigit():
            return JsonResponse({'dados': []})
        conferencias = conferencias.filter(pk=int(conferencia_id))
    dados = []
    for conferencia in conferencias:
        registro = {'id': conferencia.pk,'codigo': conferencia.codigo,'estoque': conferencia.estoque.descricao,'filial': conferencia.estoque.filial.fantasia,
            'tipo': conferencia.get_tipo_display(),'situacao': conferencia.get_situacao_display(),'responsavel': str(conferencia.responsavel.first_name),
            'observacao': conferencia.observacao or '',
            'data_abertura': (timezone.localtime(conferencia.data_abertura).strftime('%d/%m/%Y %H:%M') if conferencia.data_abertura else ''),
            'data_aprovacao': (timezone.localtime(conferencia.data_aprovacao).strftime('%d/%m/%Y %H:%M') if conferencia.data_aprovacao else ''),
            'data_finalizacao': (timezone.localtime(conferencia.data_finalizacao).strftime('%d/%m/%Y %H:%M') if conferencia.data_finalizacao else ''),
        }
        if conferencia_id:
            # Mesmos dados da view de revisão (indicadores, financeiro e itens). Os Decimals são serializados como string pelo JsonResponse.
            registro['revisao'] = montar_dados_revisao(conferencia, empresa)
        dados.append(registro)
    return JsonResponse({'dados': dados})

@login_required
@permission_required('conferencias.add_conferenciaestoque',raise_exception=True)
def abrir_conferencia(request):
    erro = []
    empresa = request.user.empresa
    template = 'conferencias/abrir.html'
    if request.method == 'POST':
        form = AberturaConferenciaForm(request.POST,empresa=empresa)
        if form.is_valid():
            filial = form.cleaned_data['filial']
            estoque_form = form.cleaned_data['estoque']
            tipo = form.cleaned_data['tipo']
            grupos_selecionados = form.cleaned_data.get('grupos')
            observacao = form.cleaned_data.get('observacao')
            try:
                with transaction.atomic():
                    # 1. BLOQUEIA E VALIDA O ESTOQUE
                    estoque = (Estoque.objects.select_for_update().select_related('filial').get(codigo=estoque_form.codigo,empresa_id=empresa.pk,filial__codigo=filial.codigo,filial__empresa_id=empresa.pk))
                    # 2. VERIFICA SE JÁ EXISTE CONFERÊNCIA ATIVA
                    conferencia_ativa = (ConferenciaEstoque.objects.filter(empresa_id=empresa.pk,estoque_id=estoque.pk,situacao__in=[
                            ConferenciaEstoque.ABERTA,ConferenciaEstoque.EM_ANDAMENTO,ConferenciaEstoque.AGUARDANDO,ConferenciaEstoque.APROVADA,]
                        ).exists()
                    )
                    if conferencia_ativa:
                        form.add_error('estoque','Já existe uma conferência ativa para este estoque.')
                        erro.append("<i class='fa-solid fa-xmark'></i> Já existe uma conferência ativa para este estoque!")
                        return render(request,template,{'form': form, 'error_messages': erro})
                    # 3. BUSCA OS PRODUTOS DA EMPRESA
                    produtos_queryset = Produto.objects.filter(empresa_id=empresa.pk)
                    if tipo == ConferenciaEstoque.GERAL:
                        produtos = list(produtos_queryset.order_by('codigo'))
                    else:
                        # GARANTE QUE OS GRUPOS SÃO DA EMPRESA
                        grupos_ids = list(grupos_selecionados.values_list('pk',flat=True))
                        produtos = list(produtos_queryset.filter(grupo__in=grupos_ids).distinct().order_by('codigo'))
                    # 4. VERIFICA SE EXISTEM PRODUTOS
                    if not produtos:
                        if tipo == ConferenciaEstoque.PARCIAL:
                            form.add_error('grupos','Os grupos selecionados não possuem produtos cadastrados.')
                            erro.append("<i class='fa-solid fa-xmark'></i> Os grupos selecionados não possuem produtos cadastrados!")
                        else:
                            form.add_error(None,'Não existem produtos cadastrados para esta empresa.')
                            erro.append("<i class='fa-solid fa-xmark'></i> Não existem produtos cadastrados para esta empresa!")
                        return render(request,template,{'form': form, 'error_messages': erro})
                    produto_ids = [produto.pk for produto in produtos]
                    # 5. GARANTE A EXISTÊNCIA DOS SALDOS
                    SaldoEstoque.objects.bulk_create(
                        [SaldoEstoque(estoque=estoque,produto_id=produto_id,quantidade=Decimal('0.000'),estoque_minimo=Decimal('0.000'),estoque_maximo=Decimal('0.000'),)
                            for produto_id in produto_ids
                        ], ignore_conflicts=True
                    )
                    # 6. BLOQUEIA OS SALDOS DO ESTOQUE
                    saldos_queryset = (SaldoEstoque.objects.select_for_update().filter(estoque_id=estoque.pk,produto_id__in=produto_ids).order_by('produto_id'))
                    saldos = {saldo.produto_id: saldo.quantidade for saldo in saldos_queryset}
                    # 7. CRIA A CONFERÊNCIA
                    conferencia = ConferenciaEstoque.objects.create(empresa=empresa,estoque=estoque,tipo=tipo,responsavel=request.user,observacao=observacao,
                        situacao=ConferenciaEstoque.ABERTA,
                    )
                    # 8. CRIA OS ITENS DA CONFERÊNCIA
                    itens = []
                    for produto in produtos:
                        saldo_atual = saldos.get(produto.pk, Decimal('0.000'))
                        itens.append(ItemConferencia(conferencia=conferencia,produto=produto,saldo_abertura=saldo_atual,saldo_sistema_contagem=saldo_atual,
                                quantidade_contada=Decimal('0.000'),status_contagem=ItemConferencia.NAO_CONTADO,total_leituras=0,
                            )
                        )
                    ItemConferencia.objects.bulk_create(itens)
            except Estoque.DoesNotExist:
                form.add_error('estoque', 'O estoque selecionado não pertence à filial ou empresa informada.')
                erro.append("<i class='fa-solid fa-xmark'></i> O estoque selecionado não pertence à filial ou empresa informada!")
            except Exception:
                logger.exception('Erro ao abrir conferência. Empresa: %s | Usuário: %s',empresa.pk, request.user.pk)
                erro.append("<i class='fa-solid fa-xmark'></i> Não foi possível abrir a conferência. Verifique os dados e tente novamente!")
            else:
                messages.success(request, f'Conferência #{conferencia.codigo} aberta com sucesso!')
                return redirect('att-conferencia', codigo=conferencia.codigo)
    else:
        form = AberturaConferenciaForm(empresa=empresa)
    return render(request,template,{'form': form, 'error_messages': erro})

@login_required
@permission_required('conferencias.change_conferenciaestoque', raise_exception=True)
def att_conferencia(request, codigo):
    empresa = request.user.empresa
    conferencia = get_object_or_404(ConferenciaEstoque.objects.select_related('estoque','estoque__filial','responsavel',),empresa=empresa,codigo=codigo,)
    situacoes_permitidas = [ConferenciaEstoque.ABERTA,ConferenciaEstoque.EM_ANDAMENTO,]
    if conferencia.situacao not in situacoes_permitidas:
        messages.warning(request,'Esta conferência não permite alterações nesta situação.')
        return redirect('lista-conferencias')
    if request.method == 'POST':
        acao = request.POST.get('acao')
        try:
            with transaction.atomic():
                conferencia_bloqueada = (ConferenciaEstoque.objects.select_for_update().get(pk=conferencia.pk,empresa=empresa,))
                if conferencia_bloqueada.situacao not in situacoes_permitidas:
                    messages.warning(request,'A situação da conferência foi alterada. Não é mais possível editar.')
                    return redirect('lista-conferencias')
                # INICIAR CONTAGEM
                if acao == 'iniciar_contagem':
                    if conferencia_bloqueada.situacao != ConferenciaEstoque.ABERTA:
                        messages.warning(request,'Esta conferência já foi iniciada ou não permite iniciar a contagem.')
                        return redirect('att-conferencia',codigo=conferencia.codigo)
                    if not conferencia_bloqueada.itens.exists():
                        messages.error(request,'Não existem produtos nesta conferência para realizar a contagem.')
                        return redirect('att-conferencia',codigo=conferencia.codigo)
                    conferencia_bloqueada.situacao = (ConferenciaEstoque.EM_ANDAMENTO)
                    conferencia_bloqueada.data_inicio_contagem = timezone.now()
                    conferencia_bloqueada.save(update_fields=['situacao','data_inicio_contagem','data_atualizacao',])
                    messages.success(request,'Contagem iniciada com sucesso!')
                    return redirect('att-conferencia',codigo=conferencia.codigo)
                elif acao == 'finalizar_contagem':
                    if conferencia_bloqueada.situacao != ConferenciaEstoque.EM_ANDAMENTO:
                        messages.warning(request,'Esta conferência não está em andamento.')
                        return redirect('att-conferencia', codigo=conferencia.codigo)
                    total_itens = conferencia_bloqueada.itens.count()
                    if total_itens == 0:
                        messages.error(request,'Não existem produtos nesta conferência.')
                        return redirect('att-conferencia', codigo=conferencia.codigo)
                    itens_pendentes = conferencia_bloqueada.itens.exclude(status_contagem__in=[ItemConferencia.CONTADO,ItemConferencia.NAO_LOCALIZADO,]).count()
                    if itens_pendentes > 0:
                        messages.warning(request,f'Não é possível finalizar. Ainda existem {itens_pendentes} produto(s) pendente(s) de contagem.')
                        return redirect('att-conferencia', codigo=conferencia.codigo)
                    conferencia_bloqueada.situacao = ConferenciaEstoque.AGUARDANDO
                    conferencia_bloqueada.save(update_fields=['situacao','data_atualizacao',])
                    messages.success(request,'Contagem finalizada! A conferência foi encaminhada para aprovação.')
                    return redirect('lista-conferencias')
                # ATUALIZAR OBSERVAÇÕES
                elif acao == 'atualizar_observacao':
                    observacao = request.POST.get('observacao','').strip()
                    conferencia_bloqueada.observacao = observacao
                    conferencia_bloqueada.save(update_fields=['observacao','data_atualizacao',])
                    messages.success(request,'Observações da conferência atualizadas com sucesso!')
                    return redirect('att-conferencia',codigo=conferencia.codigo)
                else:
                    messages.warning(request,'Ação inválida.')
        except Exception:
            logger.exception('Erro ao atualizar conferência %s. Ação: %s',conferencia.codigo,acao,)
            messages.error(request,'Erro ao processar a operação. Tente novamente.')
    conferencia.refresh_from_db()
    codigos_nao_identificados = request.session.pop(f'conferencia_codigos_nao_identificados_{codigo}',[])
    return render(request,'conferencias/att.html',{'conferencia': conferencia,'codigos_nao_identificados': codigos_nao_identificados,})

@login_required
@permission_required('conferencias.change_conferenciaestoque', raise_exception=True)
@require_POST
def ler_codigo_conferencia(request, codigo):
    empresa = request.user.empresa
    codigo_lido = request.POST.get('codigo', '').strip()
    if not codigo_lido:
        return JsonResponse({'sucesso': False,'mensagem': 'Informe ou leia um código de barras.'}, status=400)
    try:
        with transaction.atomic():
            conferencia = (ConferenciaEstoque.objects.select_for_update().get(empresa=empresa,codigo=codigo,situacao=ConferenciaEstoque.EM_ANDAMENTO))
            # 1. Buscar pelo código principal
            produto = (Produto.objects.filter(empresa=empresa,codigo=codigo_lido).first())
            # 2. Se não encontrar, buscar pelo código secundário
            if not produto:
                codigo_secundario = (CodigoProduto.objects.select_related('produto').filter(empresa=empresa,codigo=codigo_lido).first())
                if codigo_secundario:
                    produto = codigo_secundario.produto
            if not produto:
                return JsonResponse({'sucesso': False,'mensagem': f'Nenhum produto encontrado para o código {codigo_lido}.'}, status=404)
            # 3. Localizar o produto na conferência
            item = (ItemConferencia.objects.select_for_update().filter(conferencia=conferencia,produto=produto).first())
            if not item:
                return JsonResponse({'sucesso': False,'mensagem': (f'O produto {produto} não pertence a esta conferência.')}, status=404)
            # 4. Incrementar quantidade física
            quantidade_anterior = item.quantidade_contada or Decimal('0')
            quantidade_nova = quantidade_anterior + Decimal('1.000')
            item.quantidade_contada = quantidade_nova
            item.status_contagem = 'CONTADO'
            item.motivo_nao_localizado = ''
            item.observacao_nao_localizado = ''
            item.total_leituras = (item.total_leituras or 0) + 1
            item.usuario_contagem = request.user
            item.data_contagem = timezone.now()
            item.save(update_fields=['quantidade_contada','status_contagem','total_leituras','usuario_contagem','data_contagem', 'motivo_nao_localizado','observacao_nao_localizado',])
            # 5. Registrar histórico da bipagem
            LeituraConferencia.objects.create(item=item,codigo_lido=codigo_lido,quantidade=Decimal('1.000'),usuario=request.user,)
            diferenca = (quantidade_nova - (item.saldo_sistema_contagem or Decimal('0')))
            return JsonResponse({'sucesso': True,'item_id': item.pk,'produto': item.produto.desc_prod,'quantidade': str(item.quantidade_contada),'diferenca': str(item.diferenca),
                'status': item.status_contagem,'total_leituras': item.total_leituras,
            })
    except ConferenciaEstoque.DoesNotExist:
        return JsonResponse({'sucesso': False,'mensagem': 'Conferência não encontrada ou não está em andamento.'}, status=404)
    except Exception:
        logger.exception('Erro ao registrar leitura na conferência %s.',codigo)
        return JsonResponse({'sucesso': False,'mensagem': 'Erro interno ao processar a leitura.'}, status=500)

@login_required
@permission_required('conferencias.change_conferenciaestoque', raise_exception=True)
@require_POST
def marcar_item_nao_localizado(request, codigo):
    empresa = request.user.empresa
    try:
        item_id = request.POST.get('item_id')
        motivo = request.POST.get('motivo', '').strip()
        observacao = request.POST.get('observacao', '').strip()
        if not item_id:
            return JsonResponse({'sucesso': False,'erro': 'Item da conferência não informado.'}, status=400)
        motivos_validos = dict(ItemConferencia.MOTIVO_NAO_LOCALIZADO_CHOICES)
        if motivo not in motivos_validos:
            return JsonResponse({'sucesso': False,'erro': 'Selecione um motivo válido.'}, status=400)
        with transaction.atomic():
            conferencia = get_object_or_404(ConferenciaEstoque.objects.select_for_update(),empresa=empresa,codigo=codigo,)
            if conferencia.situacao != ConferenciaEstoque.EM_ANDAMENTO:
                return JsonResponse({'sucesso': False,'erro': 'Esta conferência não está em andamento.'}, status=400)
            item = get_object_or_404(ItemConferencia.objects.select_for_update().select_related('produto'),pk=item_id,conferencia=conferencia,produto__empresa=empresa,)
            item.quantidade_contada = Decimal('0.000')
            item.status_contagem = ItemConferencia.NAO_LOCALIZADO
            item.motivo_nao_localizado = motivo
            item.observacao_nao_localizado = observacao
            item.usuario_contagem = request.user
            item.data_contagem = timezone.now()
            item.save(update_fields=['quantidade_contada','status_contagem','motivo_nao_localizado','observacao_nao_localizado','usuario_contagem','data_contagem','data_atualizacao',])
            diferenca = item.diferenca
            return JsonResponse({
                'sucesso': True,'mensagem': 'Produto marcado como não localizado.','item_id': item.pk,'quantidade': str(item.quantidade_contada),'saldo_sistema': str(item.saldo_sistema_contagem),
                'diferenca': str(diferenca),'possui_divergencia': item.possui_divergencia,'status': item.status_contagem,'status_texto': item.get_status_contagem_display(),'motivo': item.get_motivo_nao_localizado_display(),
                'observacao': item.observacao_nao_localizado,
            })
    except Exception:
        logger.exception('Erro ao marcar item como não localizado na conferência %s',codigo)
        return JsonResponse({'sucesso': False,'erro': 'Ocorreu um erro ao marcar o produto como não localizado.'}, status=500)

@login_required
@permission_required('conferencias.change_conferenciaestoque', raise_exception=True)
@require_POST
def atualizar_quantidade_conferencia(request, codigo):
    empresa = request.user.empresa
    try:
        item_id = request.POST.get('item_id')
        quantidade_raw = request.POST.get('quantidade', '').strip()
        if not item_id:
            return JsonResponse({'sucesso': False,'erro': 'Item da conferência não informado.'}, status=400)
        if not quantidade_raw:
            return JsonResponse({'sucesso': False,'erro': 'Informe a quantidade contada.'}, status=400)
        # Aceita vírgula ou ponto como separador decimal.
        quantidade_raw = quantidade_raw.replace(',', '.')
        try:
            quantidade = Decimal(quantidade_raw)
        except InvalidOperation:
            return JsonResponse({'sucesso': False,'erro': 'Quantidade inválida.'}, status=400)
        if not quantidade.is_finite() or quantidade < 0:
            return JsonResponse({'sucesso': False,'erro': 'A quantidade deve ser um número válido maior ou igual a zero.'}, status=400)
        # O campo do modelo possui 3 casas decimais.
        if quantidade.as_tuple().exponent < -3:
            return JsonResponse({'sucesso': False,'erro': 'Informe no máximo 3 casas decimais.'}, status=400)
        with transaction.atomic():
            conferencia = get_object_or_404(ConferenciaEstoque.objects.select_for_update(),empresa=empresa,codigo=codigo,)
            if conferencia.situacao != ConferenciaEstoque.EM_ANDAMENTO:
                return JsonResponse({'sucesso': False,'erro': 'Esta conferência não está em andamento.'}, status=400)
            item = get_object_or_404(ItemConferencia.objects.select_for_update().select_related('produto'),pk=item_id,conferencia=conferencia,produto__empresa=empresa,)
            item.quantidade_contada = quantidade
            item.status_contagem = 'CONTADO'
            item.motivo_nao_localizado = ''
            item.observacao_nao_localizado = ''
            item.usuario_contagem = request.user
            item.data_contagem = timezone.now()
            item.save(update_fields=['quantidade_contada','status_contagem','usuario_contagem','data_contagem','motivo_nao_localizado','observacao_nao_localizado',])
            diferenca = (quantidade - item.saldo_sistema_contagem)
            return JsonResponse({'sucesso': True,'mensagem': 'Quantidade atualizada com sucesso.','item_id': item.pk,'quantidade': str(item.quantidade_contada),
                'saldo_sistema': str(item.saldo_sistema_contagem),'diferenca': str(diferenca),'possui_divergencia': diferenca != 0,'total_leituras': item.total_leituras,
                'status': item.status_contagem,
            })
    except Exception:
        logger.exception('Erro ao atualizar quantidade da conferência %s',codigo)
        return JsonResponse({'sucesso': False,'erro': 'Ocorreu um erro ao atualizar a quantidade.'}, status=500)

@login_required
@permission_required('conferencias.view_conferenciaestoque', raise_exception=True)
def revisar_conferencia_ajax(request, codigo):
    empresa = request.user.empresa
    conferencia = get_object_or_404(ConferenciaEstoque.objects.select_related('estoque', 'estoque__filial', 'responsavel').filter(
            empresa_id=empresa.pk,estoque__empresa_id=empresa.pk,estoque__filial__empresa_id=empresa.pk,codigo=codigo,situacao=ConferenciaEstoque.AGUARDANDO,
        )
    )
    dados = montar_dados_revisao(conferencia, empresa)
    return JsonResponse({'success': True, **dados})

@login_required
@permission_required('conferencias.change_conferenciaestoque',raise_exception=True)
@require_POST
def aprovar_conferencia(request, codigo):
    empresa = request.user.empresa
    try:
        with transaction.atomic():
            # Bloqueia a conferência para impedir aprovações simultâneas.
            conferencia = get_object_or_404(ConferenciaEstoque.objects.select_for_update(),codigo=codigo,empresa=empresa,)
            if conferencia.situacao != 'AGUARDANDO':
                return JsonResponse({'success': False,'message': ('Esta conferência não está aguardando aprovação ou já foi aprovada.')}, status=400)
            # Bloqueia os itens durante o processamento.
            itens = list(ItemConferencia.objects.select_for_update().filter(conferencia=conferencia).select_related('produto').order_by('id'))
            if not itens:
                return JsonResponse({'success': False,'message': 'A conferência não possui itens.'}, status=400)
            # Verifica se ainda existem itens não contados.
            pendentes = [item for item in itens if item.status_contagem == 'NAO_CONTADO']
            if pendentes:
                return JsonResponse({'success': False,'message': (f'Existem {len(pendentes)} itens que ainda não foram contados.')}, status=400)
            total_ajustados = 0
            total_sem_divergencia = 0
            for item in itens:
                produto = item.produto
                # Quantidade considerada na contagem.
                quantidade_contada = (item.quantidade_contada if item.quantidade_contada is not None else Decimal('0.000'))
                saldo_sistema = (item.saldo_sistema_contagem if item.saldo_sistema_contagem is not None else Decimal('0.000'))
                diferenca = quantidade_contada - saldo_sistema
                if diferenca == 0:
                    total_sem_divergencia += 1
                    continue
                # Obtém o saldo atual com bloqueio.
                saldo_atual = obter_saldo(conferencia.estoque,produto,bloquear=True)
                # Preserva as movimentações ocorridas durante a contagem.
                nova_quantidade = (saldo_atual.quantidade + diferenca)
                if nova_quantidade < 0:
                    raise ValueError(f'O ajuste do produto {produto} resultaria em estoque negativo.')
                ajustar_estoque(estoque=conferencia.estoque,produto=produto,nova_quantidade=nova_quantidade,usuario=request.user,
                    descricao=(f'Ajuste por aprovação da conferência #{conferencia.codigo}')
                )
                total_ajustados += 1
            # Registra a aprovação.
            conferencia.situacao = ConferenciaEstoque.FINALIZADA
            conferencia.data_encerramento = timezone.now()
            conferencia.aprovado_por = request.user
            conferencia.data_aprovacao = timezone.now()
            conferencia.save(update_fields=['situacao','aprovado_por','data_aprovacao', 'data_encerramento', 'data_atualizacao'])
        return JsonResponse({'success': True,'message': 'Conferência aprovada com sucesso!','total_ajustados': total_ajustados,'total_sem_divergencia': total_sem_divergencia,})
    except ValueError as e:
        return JsonResponse({'success': False,'message': str(e),}, status=400)
    except Exception:
        logger.exception('Erro ao aprovar conferência %s',codigo)
        return JsonResponse({'success': False,'message': ('Ocorreu um erro ao aprovar a conferência. Nenhuma alteração foi efetivada.')}, status=500)

def montar_dados_revisao(conferencia, empresa):
    # Monta os dados utilizados tanto na revisão AJAX quanto no relatório PDF.
    itens = (ItemConferencia.objects.filter(conferencia_id=conferencia.pk,conferencia__empresa_id=empresa.pk,produto__empresa_id=empresa.pk,)
        .select_related('produto').order_by('produto__desc_prod', 'produto__codigo')
    )
    lista_itens = []
    total_itens = 0
    total_contados = 0
    total_nao_contados = 0
    total_divergencias = 0
    total_nao_localizados = 0
    total_sem_divergencia = 0
    ajustes_positivos = Decimal('0.000')
    ajustes_negativos = Decimal('0.000')
    saldo_liquido = Decimal('0.000')
    total_custo_conferido = Decimal('0.00')
    custo_diferencas_positivas = Decimal('0.00')
    custo_diferencas_negativas = Decimal('0.00')
    for item in itens:
        sistema = item.saldo_sistema_contagem
        contado = item.quantidade_contada
        diferenca = item.diferenca
        custo_unitario = item.produto.vl_compra or Decimal('0.00')
        total_itens += 1
        if item.status_contagem == ItemConferencia.NAO_CONTADO:
            total_nao_contados += 1
            custo_diferenca_item = Decimal('0.00')
        else:
            total_contados += 1
            total_custo_conferido += contado * custo_unitario
            if item.status_contagem == ItemConferencia.NAO_LOCALIZADO:
                total_nao_localizados += 1
            if diferenca != Decimal('0.000'):
                total_divergencias += 1
                if diferenca > 0:
                    ajustes_positivos += diferenca
                    custo_diferencas_positivas += diferenca * custo_unitario
                else:
                    ajustes_negativos += abs(diferenca)
                    custo_diferencas_negativas += abs(diferenca) * custo_unitario
                saldo_liquido += diferenca
            elif item.status_contagem != ItemConferencia.NAO_LOCALIZADO:
                total_sem_divergencia += 1
            custo_diferenca_item = diferenca * custo_unitario
        motivo = (item.get_motivo_nao_localizado_display() if item.motivo_nao_localizado else '')
        lista_itens.append({'produto': str(item.produto),'codigo_produto': str(item.produto.codigo),'saldo_sistema': sistema,'quantidade_contada': contado,'diferenca': diferenca,
            'custo_unitario': custo_unitario,'custo_diferenca': custo_diferenca_item,'status': item.status_contagem,'status_display': item.get_status_contagem_display(),
            'motivo_nao_localizado': motivo,'observacao_nao_localizado': item.observacao_nao_localizado or '','total_leituras': item.total_leituras,
        })
    total_custo_dif = (custo_diferencas_positivas - custo_diferencas_negativas)
    def formatar_data(data):
        if not data:
            return ''
        return localtime(data).strftime('%d/%m/%Y %H:%M')
    dados = {'conferencia': {'codigo': conferencia.codigo,'tipo': conferencia.get_tipo_display(),'situacao': conferencia.get_situacao_display(), 'situacao_codigo': conferencia.situacao,
            'filial': conferencia.estoque.filial.fantasia,'estoque': conferencia.estoque.descricao,
            'responsavel': (conferencia.responsavel.get_full_name() or conferencia.responsavel.username),'data_aprovacao': formatar_data(conferencia.data_aprovacao),
            'data_abertura': formatar_data(conferencia.data_abertura),'data_inicio_contagem': formatar_data(conferencia.data_inicio_contagem),
            'data_finalizacao': formatar_data(conferencia.data_finalizacao),'observacao': conferencia.observacao or '','total_itens': total_itens,'total_contados': total_contados,
            'total_nao_contados': total_nao_contados,'total_divergencias': total_divergencias,'total_nao_localizados': total_nao_localizados,
            'total_sem_divergencia': total_sem_divergencia,'ajustes_positivos': ajustes_positivos,'ajustes_negativos': ajustes_negativos,'saldo_liquido': saldo_liquido,
            'total_custo_conferido': total_custo_conferido,'custo_diferencas_positivas': custo_diferencas_positivas,'custo_diferencas_negativas': custo_diferencas_negativas,
            'total_custo_dif': total_custo_dif,
        },'itens': lista_itens,
    }
    return dados

@login_required
@permission_required('conferencias.view_conferenciaestoque', raise_exception=True)
@require_GET
def imprimir_conferencia_pdf(request, codigo):
    empresa = request.user.empresa
    conferencia = get_object_or_404(ConferenciaEstoque.objects.select_related('estoque','estoque__filial','responsavel',).filter(
            empresa_id=empresa.pk,estoque__empresa_id=empresa.pk,estoque__filial__empresa_id=empresa.pk,codigo=codigo,
        )
    )
    dados = montar_dados_revisao(conferencia, empresa)
    contexto = {**dados,'empresa': empresa,'emitido_em': localtime(now()),}
    html_string = render(request,'conferencias/pdf.html',contexto,).content.decode('utf-8')
    pdf = HTML(string=html_string,base_url=request.build_absolute_uri('/'),).write_pdf()
    response = HttpResponse(pdf, content_type='application/pdf')
    response['Content-Disposition'] = (f'inline; filename="conferencia_{conferencia.codigo}.pdf"')
    return response

@login_required
@permission_required('conferencias.delete_conferenciaestoque', raise_exception=True)
def del_conferencia(request, codigo):
    empresa = request.user.empresa
    if request.method != 'POST':
        messages.warning(request,'O cancelamento deve ser realizado através do formulário.')
        return redirect('conferencias:lista-conferencias')
    try:
        with transaction.atomic():
            conferencia = (ConferenciaEstoque.objects.select_for_update().get(empresa=empresa,codigo=codigo,))
            situacoes_permitidas = [ConferenciaEstoque.ABERTA,ConferenciaEstoque.EM_ANDAMENTO,]
            if conferencia.situacao not in situacoes_permitidas:
                messages.error(request,'Esta conferência não pode ser cancelada nesta situação.')
                return redirect('lista-conferencias')
            conferencia.situacao = ConferenciaEstoque.CANCELADA
            conferencia.data_encerramento = timezone.now()
            conferencia.save(update_fields=['situacao','data_encerramento','data_atualizacao',])
        messages.success(request,f'Conferência #{conferencia.codigo} cancelada com sucesso!')
    except ConferenciaEstoque.DoesNotExist:
        messages.error(request,'Conferência não encontrada.')
    except Exception:
        messages.error(request,'Não foi possível cancelar a conferência.')
    return redirect('lista-conferencias')