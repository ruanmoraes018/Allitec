from django.shortcuts import render, get_object_or_404, redirect
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.core.paginator import Paginator
from django.http import JsonResponse
from util.permissoes import verifica_permissao
from util.logs import registrar_log, gerar_alteracoes
from .models import TransferenciaEstoque, ItemTransferencia
from .forms import TransferenciaEstoqueForm
from django.views.decorators.http import require_GET, require_POST
from filiais.models import Filial
import json
from decimal import Decimal, InvalidOperation
from django.core.exceptions import ObjectDoesNotExist, ValidationError
from produtos.models import Produto, SaldoEstoque
from django.db import transaction, IntegrityError, DatabaseError
from datetime import datetime
import copy
import base64
import mimetypes
from django.template.loader import render_to_string
from django.utils import timezone
from weasyprint import HTML
from django.http import HttpResponse
from estoques.models import Estoque

@login_required
@require_GET
def estoque_padrao_filial(request, codigo):
    empresa = request.user.empresa
    filial = get_object_or_404(Filial,codigo=codigo,empresa=empresa)
    estoques = Estoque.objects.filter(empresa=empresa,filial=filial).order_by('codigo')
    padrao = TransferenciaEstoque._estoque_padrao(filial)
    # Garantir que o estoque padrão pertence à empresa e filial
    if padrao and (padrao.empresa_id != empresa.pk or padrao.filial_id != filial.pk):
        padrao = None
    return JsonResponse({'id': padrao.pk if padrao else None,'codigo': padrao.codigo if padrao else None,'nome': str(padrao) if padrao else '','estoques': [{'id': e.pk,'codigo': e.codigo,'nome': str(e)}
            for e in estoques
        ]
    })

@login_required
@require_GET
def saldo_produto_estoque(request):
    empresa = request.user.empresa

    try:
        estoque_id = int(request.GET.get('estoque') or 0)
        produto_id = int(request.GET.get('produto') or 0)
    except (TypeError, ValueError):
        return JsonResponse({'saldo': '0'}, status=400)

    saldo = SaldoEstoque.objects.filter(
        estoque_id=estoque_id,
        estoque__empresa=empresa,
        estoque__filial__empresa=empresa,
        produto_id=produto_id,
        produto__empresa=empresa,
    ).values_list(
        'quantidade',
        flat=True
    ).first()

    return JsonResponse({
        'saldo': str(saldo if saldo is not None else Decimal('0'))
    })

def _parse_itens(raw, empresa):
    try: dados = json.loads(raw or '[]')
    except json.JSONDecodeError: raise ValidationError('Itens em formato inválido.')
    if not dados: raise ValidationError('Adicione ao menos um item.')
    try: codigos = [int(d['codigo']) for d in dados]
    except (KeyError, TypeError, ValueError): raise ValidationError('Item inválido.')
    if len(set(codigos)) != len(codigos): raise ValidationError('Há produtos repetidos na lista.')
    produtos = {p.codigo: p for p in Produto.objects.filter(codigo__in=codigos, empresa=empresa)}
    itens = []
    for d in dados:
        p = produtos.get(int(d['codigo']))
        if not p: raise ValidationError('Produto não encontrado para esta empresa.')
        try: qtd = Decimal(str(d['quantidade']))
        except (InvalidOperation, KeyError): raise ValidationError(f'Quantidade inválida para "{p.desc_prod}".')
        if qtd <= 0: raise ValidationError(f'Quantidade deve ser maior que zero em "{p.desc_prod}".')
        itens.append((p, qtd))
    return itens

def _itens_json(pares):
    return json.dumps([{'codigo': p.codigo, 'descricao': p.desc_prod, 'quantidade': str(q)} for p, q in pares])

def _itens_json_do_post(raw, empresa):
    try:
        dados = json.loads(raw or '[]')
        prods = {p.codigo: p for p in Produto.objects.filter(codigo__in=[int(d['codigo']) for d in dados], empresa=empresa)}
        return _itens_json([(prods[int(d['codigo'])], d['quantidade']) for d in dados if int(d['codigo']) in prods])
    except Exception:
        return '[]'

def _formatar_erro(e):
    """Mesma tradução de exceções que você usa nas views de cliente, num lugar só."""
    ic = "<i class='fa-solid fa-xmark'></i>"
    if isinstance(e, ObjectDoesNotExist): return f"{ic} Objeto não encontrado!"
    if isinstance(e, IntegrityError): return f"{ic} Erro de integridade: {e.__cause__ or e}"
    if isinstance(e, DatabaseError): return f"{ic} Erro de banco: {e}"
    if isinstance(e, ValidationError): return f"{ic} {' '.join(e.messages)}"
    if isinstance(e, ValueError): return f"{ic} {e}"
    return f"{ic} Erro inesperado: {e}"

@verifica_permissao('transferencias.view_transferenciaestoque')
@login_required
def lista_transferencias(request):
    s = request.GET.get('s')
    tp = request.GET.get('tp')
    f_s = request.GET.get('sit')
    f_org = request.GET.get('f_org')
    f_dst = request.GET.get('f_dst')
    dt_ini = request.GET.get('dt_ini')
    dt_fim = request.GET.get('dt_fim')
    p_dt = request.GET.get('p_dt')
    reg = request.GET.get('reg', '10')
    empresa = request.user.empresa
    transferencias =(TransferenciaEstoque.objects.filter(empresa=empresa).select_related('filial_origem','filial_destino','estoque_origem','estoque_destino','usuario_criacao'))
    if tp == 'num' and s:
        try: transferencias = transferencias.filter(codigo=int(s))
        except ValueError: transferencias = TransferenciaEstoque.objects.none()
    elif tp == 'obs' and s:
        transferencias = transferencias.filter(observacao__icontains=s)
    if p_dt == 'Sim' and dt_ini and dt_fim:
        try:
            dt_ini_dt = datetime.strptime(dt_ini, '%d/%m/%Y').date()
            dt_fim_dt = datetime.strptime(dt_fim, '%d/%m/%Y').date()
            transferencias = transferencias.filter(data_criacao__date__range=(dt_ini_dt, dt_fim_dt))
        except ValueError: transferencias = TransferenciaEstoque.objects.none()
    if f_s in dict(TransferenciaEstoque.STATUS_CHOICES): transferencias = transferencias.filter(status=f_s)
    if f_org: transferencias = transferencias.filter(filial_origem__codigo=f_org)
    if f_dst: transferencias = transferencias.filter(filial_destino__codigo=f_dst)
    transferencias = transferencias.order_by('codigo')
    if reg == 'todos': num_pagina = transferencias.count() or 1
    else:
        try: num_pagina = int(reg)
        except ValueError: num_pagina = 10
    paginator = Paginator(transferencias, num_pagina)
    transferencias = paginator.get_page(request.GET.get('page'))
    return render(request, 'transferencias/lista.html', {
        'transferencias': transferencias, 's': s, 'tp': tp, 'sit': f_s, 'f_org': f_org, 'f_dst': f_dst,'dt_ini': dt_ini, 'dt_fim': dt_fim, 'p_dt': p_dt, 'reg': reg,
        'filiais': Filial.objects.filter(empresa=empresa), 'status_choices': TransferenciaEstoque.STATUS_CHOICES,
    })

@verifica_permissao('transferencias.add_transferenciaestoque')
@login_required
def add_transferencia(request):
    error_messages = []
    if not request.user.has_perm('transferencias.add_transferenciaestoque'):
        messages.info(request, 'Você não tem permissão para adicionar transferências.')
        return redirect('/transferencias/lista/')
    empresa = request.user.empresa
    if not empresa:
        messages.error(request, 'Erro crítico: Seu usuário não está vinculado a nenhuma empresa cadastrada.')
        return redirect('/transferencias/lista/')
    tpl = 'transferencias/add.html'
    if request.method != 'POST':
        form = TransferenciaEstoqueForm(empresa=empresa, user=request.user)
        return render(request, tpl, {'form': form, 'error_messages': error_messages, 'itens_json': '[]'})
    form = TransferenciaEstoqueForm(data=request.POST, empresa=empresa, user=request.user)
    raw_itens = request.POST.get('itens_json')
    itens = []
    try: itens = _parse_itens(raw_itens, empresa)
    except ValidationError as e: error_messages.append(f"<i class='fa-solid fa-xmark'></i> {e.messages[0]}")
    if not form.is_valid():
        for field in form:
            for error in field.errors:
                error_messages.append(f"<i class='fa-solid fa-xmark'></i> Campo ({field.label}): {error}")
        for error in form.non_field_errors():
            error_messages.append(f"<i class='fa-solid fa-xmark'></i> {error}")
    if error_messages:
        return render(request, tpl, {'form': form, 'error_messages': error_messages, 'itens_json': _itens_json_do_post(raw_itens, empresa)})
    try:
        with transaction.atomic():
            t = form.save(commit=False)
            t.empresa = empresa
            t.usuario_criacao = request.user
            t.save()
            ItemTransferencia.objects.bulk_create([ItemTransferencia(transferencia=t, produto=p, quantidade=q) for p, q in itens])
            registrar_log(request, "CRIAR", "Transferência de Estoque", f"#{t.codigo}",
                f"Adicionou a transferência: {t.codigo} ({t.filial_origem} → {t.filial_destino})", t.id, gerar_alteracoes(obj_novo=t))
            if request.POST.get('efetivar') == '1':
                if not request.user.has_perm('transferencias.aprovar_transferencia'):
                    raise ValueError('Você não tem permissão para aprovar transferências.')
                t.efetivar(usuario=request.user)  # ValidationError aqui desfaz tudo (rollback do atomic)
                registrar_log(request, "APROVAR", "Transferência de Estoque", f"#{t.codigo}", f"Aprovou a transferência: {t.codigo}", t.id, None)
        messages.success(request, 'Transferência adicionada com sucesso!')
        return redirect('/transferencias/lista/?tp=num&s=' + str(t.codigo))
    except Exception as e:
        error_messages.append(_formatar_erro(e))
    return render(request, tpl, {'form': form, 'error_messages': error_messages, 'itens_json': _itens_json_do_post(raw_itens, empresa)})

@verifica_permissao('transferencias.change_transferenciaestoque')
@login_required
def att_transferencia(request, codigo):
    error_messages = []
    empresa = request.user.empresa
    t = get_object_or_404(TransferenciaEstoque, codigo=codigo, empresa=empresa)
    if not request.user.has_perm('transferencias.change_transferenciaestoque'):
        messages.info(request, 'Você não tem permissão para editar transferências.')
        return redirect('/transferencias/lista/')
    if t.status != TransferenciaEstoque.PENDENTE:
        messages.info(request, 'Apenas transferências em PENDENTE podem ser editadas.')
        return redirect('/transferencias/lista/')
    tpl = 'transferencias/att.html'
    if request.method != 'POST':
        form = TransferenciaEstoqueForm(instance=t, empresa=empresa, user=request.user)
        itens_json = _itens_json([(i.produto, i.quantidade) for i in t.itens.select_related('produto')])
        return render(request, tpl, {'form': form, 't': t, 'error_messages': error_messages, 'itens_json': itens_json})
    form = TransferenciaEstoqueForm(request.POST, instance=t, empresa=empresa, user=request.user)
    raw_itens = request.POST.get('itens_json')
    itens = []
    try: itens = _parse_itens(raw_itens, empresa)
    except ValidationError as e: error_messages.append(f"<i class='fa-solid fa-xmark'></i> {e.messages[0]}")
    if not form.is_valid():
        for field in form:
            for error in field.errors:
                error_messages.append(f"<i class='fa-solid fa-xmark'></i> Campo ({field.label}): {error}")
        for error in form.non_field_errors():
            error_messages.append(f"<i class='fa-solid fa-xmark'></i> {error}")
    if error_messages:
        return render(request, tpl, {'form': form, 't': t, 'error_messages': error_messages, 'itens_json': _itens_json_do_post(raw_itens, empresa)})
    try:
        with transaction.atomic():
            # Trava o cabeçalho e reconfere o status (outro usuário pode ter aprovado/cancelado enquanto editava)
            atual = TransferenciaEstoque.objects.select_for_update().get(pk=t.pk)
            if atual.status != TransferenciaEstoque.PENDENTE:
                raise ValueError('Esta transferência não está mais pendente.')
            it_old = copy.deepcopy(atual)
            t = form.save(commit=False)
            t.save()
            t.itens.all().delete()
            ItemTransferencia.objects.bulk_create([ItemTransferencia(transferencia=t, produto=p, quantidade=q) for p, q in itens])
            registrar_log(request, "ALTERAR", "Transferência de Estoque", f"#{t.codigo}", f"Alterou a transferência: {t.codigo}", t.id, gerar_alteracoes(it_old, t))
            if request.POST.get('efetivar') == '1':
                if not request.user.has_perm('transferencias.aprovar_transferencia'):
                    raise ValueError('Você não tem permissão para aprovar transferências.')
                t.efetivar(usuario=request.user)
                registrar_log(request, "APROVAR", "Transferência de Estoque", f"#{t.codigo}", f"Aprovou a transferência: {t.codigo}", t.id, None)
        messages.success(request, 'Transferência atualizada com sucesso!')
        next_url = request.POST.get('next') or request.GET.get('next')
        if next_url: return redirect(next_url)
        return redirect('/transferencias/lista/?tp=num&s=' + str(t.codigo))
    except Exception as e:
        error_messages.append(_formatar_erro(e))
    return render(request, tpl, {'form': form, 't': t, 'error_messages': error_messages, 'itens_json': _itens_json_do_post(raw_itens, empresa)})

@verifica_permissao('transferencias.aprovar_transferencia')
@login_required
@require_POST
def aprovar_transferencia(request, codigo):
    if not request.user.has_perm('transferencias.aprovar_transferencia'):
        messages.info(request, 'Você não tem permissão para aprovar transferências.')
        return redirect('/transferencias/lista/')
    try:
        with transaction.atomic():
            t = get_object_or_404(TransferenciaEstoque, codigo=codigo, empresa=request.user.empresa)
            t.efetivar(usuario=request.user)
            registrar_log(request, "APROVAR", "Transferência de Estoque", f"#{t.codigo}",
                f"Aprovou a transferência: {t.codigo} ({t.filial_origem} → {t.filial_destino})", t.id, None)
        messages.success(request, f'Transferência #{codigo} aprovada com sucesso!')
    except Exception as e:
        messages.error(request, _formatar_erro(e))
    return redirect(request.POST.get('next') or '/transferencias/lista/')

@verifica_permissao('transferencias.cancelar_transferencia')
@login_required
@require_POST
def cancelar_transferencia(request, codigo):
    if not request.user.has_perm('transferencias.cancelar_transferencia'):
        messages.info(request, 'Você não tem permissão para cancelar transferências.')
        return redirect('/transferencias/lista/')
    try:
        with transaction.atomic():
            t = get_object_or_404(TransferenciaEstoque.objects.select_for_update(), codigo=codigo, empresa=request.user.empresa)
            t.cancelar(usuario=request.user)
            registrar_log(request, "CANCELAR", "Transferência de Estoque", f"#{t.codigo}", f"Cancelou a transferência: {t.codigo}", t.id, None)
        messages.success(request, f'Transferência #{codigo} cancelada com sucesso!')
    except Exception as e:
        messages.error(request, _formatar_erro(e))
    return redirect(request.POST.get('next') or '/transferencias/lista/')

@verifica_permissao('transferencias.delete_transferenciaestoque')
@login_required
@require_POST
def del_transferencia(request, codigo):
    if not request.user.has_perm('transferencias.delete_transferenciaestoque'):
        messages.info(request, 'Você não tem permissão para deletar transferências.')
        return redirect('/transferencias/lista/')
    try:
        with transaction.atomic():
            t = get_object_or_404(TransferenciaEstoque.objects.select_for_update(), codigo=codigo, empresa=request.user.empresa)
            if t.status == TransferenciaEstoque.CONCLUIDA:
                raise ValueError('Transferências concluídas não podem ser excluídas (os movimentos de estoque já foram gerados). Cadastre uma transferência inversa.')
            registrar_log(request, "EXCLUIR", "Transferência de Estoque", f"#{t.codigo}", f"Excluiu a transferência: {t.codigo}", t.id, gerar_alteracoes(obj_antigo=t))
            t.delete()
        messages.success(request, 'Transferência deletada com sucesso!')
    except Exception as e:
        messages.error(request, _formatar_erro(e))
    return redirect('/transferencias/lista/')

def _fmt_br(valor, casas=2):
    """1234.5 → '1.234,50' (independe das configurações de localização do Django)."""
    txt = f"{Decimal(valor or 0):,.{casas}f}"
    return txt.replace(',', 'X').replace('.', ',').replace('X', '.')

def _logo_data_uri(filial):
    if not filial or not filial.logo:
        return None
    try:
        with filial.logo.open('rb') as arquivo:
            conteudo = arquivo.read()
        mime, _ = mimetypes.guess_type(filial.logo.name)
        if not mime:
            mime = 'image/png'
        encoded = base64.b64encode(conteudo).decode('utf-8')
        return f'data:{mime};base64,{encoded}'
    except Exception as e:
        print(f'Erro ao carregar logo da filial: {e}')
        return None

@verifica_permissao('transferencias.view_transferenciaestoque')
@login_required
def pdf_transferencia(request, codigo):
    empresa = request.user.empresa
    t = get_object_or_404(TransferenciaEstoque.objects.select_related('filial_origem','filial_destino','estoque_origem','estoque_destino','usuario_criacao','usuario_efetivacao'),codigo=codigo,empresa=empresa)
    mostrar_custo = request.GET.get('custo') == '1'
    mostrar_totais = request.GET.get('totais') == '1'
    itens, tot_qtd, tot_custo = [], Decimal('0'), Decimal('0')
    for i in t.itens.select_related('produto__unidProd').order_by('produto__codigo'):
        p = i.produto
        custo_unit = p.vl_compra or Decimal('0')
        custo_total = custo_unit * i.quantidade
        tot_qtd += i.quantidade
        tot_custo += custo_total
        itens.append({'codigo':p.codigo,'descricao':p.desc_prod,'unid':p.unidProd.nome_unidade,'quantidade':_fmt_br(i.quantidade, 3),'custo_unit':_fmt_br(custo_unit),'custo_total':_fmt_br(custo_total)})
    html = render_to_string('transferencias/pdf.html', {'t': t,'itens': itens,'logo': _logo_data_uri(t.filial_origem),'mostrar_custo': mostrar_custo,'mostrar_totais': mostrar_totais,'tot_itens': len(itens),
        'tot_qtd': _fmt_br(tot_qtd, 3),'tot_custo': _fmt_br(tot_custo),'emitido_em': timezone.localtime(),'emitido_por': request.user,
    }, request=request)
    pdf = HTML(string=html, base_url=request.build_absolute_uri('/')).write_pdf()
    resp = HttpResponse(pdf, content_type='application/pdf')
    resp['Content-Disposition'] = f'inline; filename="transferencia_{t.codigo}.pdf"'
    return resp