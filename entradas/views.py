from datetime import datetime, date
from django.shortcuts import render, get_object_or_404, redirect
from django.core.paginator import Paginator
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse, HttpResponseForbidden, HttpResponse
from util.permissoes import verifica_permissao, verifica_alguma_permissao
from decimal import Decimal, InvalidOperation
from django.views.decorators.http import require_POST
from filiais.models import Filial
from .models import Entrada, EntradaProduto, EntradaProdutoTabela, CobrancaEntrada
from .forms import EntradaForm
from django.db import DatabaseError, IntegrityError, transaction, models
from django.core.exceptions import ObjectDoesNotExist
import re
import xml.etree.ElementTree as ET
from produtos.models import Produto, ProdutoFornecedor, CodigoProduto, ProdutoTabela
from fornecedores.models import Fornecedor
from unidades.models import Unidade
from marcas.models import Marca
from grupos.models import Grupo
from bairros.models import Bairro
from cidades.models import Cidade
from estoques.models import Estoque
from estados.models import Estado
from tabelas_preco.models import TabelaPreco
from contas_pagar.models import ContaPagar
from tipo_cobranca.models import TipoCobranca
import json
from django.db.models import Q
from util.logs import gerar_alteracoes, registrar_log
from django.utils import timezone
from util.filiais import aplicar_filtro_filial
import base64
import requests
from django.conf import settings
from produtos.services import efetivar_item_entrada, cancelar_item_entrada

def parse_decimal(value):
    if value is None or value == "": return Decimal("0")
    try: return Decimal(str(value).replace(",", "."))
    except InvalidOperation: return Decimal("0")

@verifica_permissao('entradas.view_entrada')
@login_required
def lista_entradas(request):
    s = request.GET.get('s')
    f_s = request.GET.get('sit')
    tp_dt = request.GET.get('tp_dt')
    dt_ini = request.GET.get('dt_ini')
    dt_fim = request.GET.get('dt_fim')
    por_dt = request.GET.get('p_dt')
    forn = request.GET.get('forn')
    fil = request.GET.get('fil')
    reg = request.GET.get('reg', '10')
    hoje = datetime.today()
    empresa = request.user.empresa
    entradas = Entrada.objects.filter(empresa=empresa).prefetch_related("itens__produto")
    # Aplica a regra de acesso às filiais
    entradas, aguardando_filial = aplicar_filtro_filial(request, entradas)
    if s: entradas = entradas.filter(numeracao__icontains=s).order_by('numeracao')
    # Filtro por data
    if por_dt == 'Sim' and dt_ini and dt_fim:
        try:
            # Converter as datas de entrada de string para date
            dt_ini_dt = datetime.strptime(dt_ini, '%d/%m/%Y').date()
            dt_fim_dt = datetime.strptime(dt_fim, '%d/%m/%Y').date()
            if tp_dt == 'Emissão': entradas = entradas.filter(dt_emi__range=(dt_ini_dt, dt_fim_dt))
            elif tp_dt == 'Entrega': entradas = entradas.filter(dt_ent__range=(dt_ini_dt, dt_fim_dt))
        except ValueError: entradas = Entrada.objects.none()
    # Apenas aplica o filtro do dia atual se nenhum filtro estiver ativo
    filtros_ativos = any([s, f_s, por_dt == 'Sim', forn, tp_dt and tp_dt != 'Todos'])
    if not filtros_ativos and not aguardando_filial: entradas = entradas.filter(dt_emi=hoje, situacao='Pendente')
    # Filtro por situação
    if f_s and f_s != 'Todos': entradas = entradas.filter(situacao=f_s)
    # Filtro por cliente
    if forn: entradas = entradas.filter(fornecedor__codigo=forn)
    fornecedores = Fornecedor.objects.filter(empresa=request.user.empresa)
    filiais = Filial.objects.filter(empresa=request.user.empresa)
    # Paginação
    if reg == 'todos': num_pagina = entradas.count() or 1
    else:
        try: num_pagina = int(reg) if int(reg) > 0 else 10
        except ValueError: num_pagina = 10
    paginator = Paginator(entradas, num_pagina)
    page = request.GET.get('page')
    entradas = paginator.get_page(page)
    for entrada in entradas:
        entrada.cobrancas_json = json.dumps([{"numero": c.numero, "num_tp_conta": c.num_tp_conta, "tp_conta": c.tp_conta, "vencimento": c.vencimento.isoformat(), "valor": str(c.valor),}
            for c in entrada.cobrancas.all().order_by("ordem")
        ])
    return render(request,'entradas/lista.html',{'entradas':entradas,'s':s,'forn':forn,'fil':fil,'fornecedores':fornecedores,'filiais':filiais,'dt_ini':dt_ini,'dt_fim':dt_fim,
        'p_dt':por_dt, 'tp_dt': tp_dt, 'reg': reg
    })

@login_required
def entradas_por_produto(request, produto__codigo):
    entradas = EntradaProduto.objects.filter(produto__codigo=produto__codigo, produto__empresa=request.user.empresa).select_related('entrada', 'entrada__fornecedor')
    data = []
    for ep in entradas:
        ent = ep.entrada
        data.append({'entrada_id':ent.numeracao,'data':ent.dt_ent.strftime('%d/%m/%Y') if ent.dt_ent else '','fornecedor':str(ent.fornecedor),'quantidade':float(ep.quantidade),
            'valor_unitario':float(ep.preco_unitario),'total_entrada':float(ent.total)
        })
    return JsonResponse({'entradas': data})

def somente_numeros(valor):
    return re.sub(r'\D', '', str(valor or ''))

def text(node, path, ns=None, default=''):
    if node is None: return default
    el = node.find(path, ns or {})
    return el.text.strip() if el is not None and el.text else default

def form_decimal_en(valor):
    if valor is None: return "0.00"
    return f"{float(valor):.2f}"

def parse_nfe_xml(xml_file):
    tree = ET.parse(xml_file)
    root = tree.getroot()
    ns = {'nfe': 'http://www.portalfiscal.inf.br/nfe'}
    infNFe = root.find('.//nfe:infNFe', ns)
    if infNFe is None: raise ValueError('XML inválido: infNFe não encontrada.')
    ide = infNFe.find('nfe:ide', ns)
    emit = infNFe.find('nfe:emit', ns)
    total = infNFe.find('nfe:total/nfe:ICMSTot', ns)
    dados = {'chave':'','numero':text(ide,'nfe:nNF', ns),'serie':text(ide,'nfe:serie',ns),'data_emissao':text(ide,'nfe:dhEmi',ns) or text(ide,'nfe:dEmi',ns),
        'nat_op':text(ide,'nfe:natOp',ns),'modelo':text(ide,'nfe:mod',ns),'fornecedor':{'cnpj':somente_numeros(text(emit,'nfe:CNPJ',ns)),'cpf':somente_numeros(text(emit,'nfe:CPF',ns)),
        'nome':text(emit,'nfe:xNome',ns),'fantasia':text(emit,'nfe:xFant',ns),'ie':text(emit,'nfe:IE',ns),},'total_nota':parse_decimal(text(total,'nfe:vNF',ns)),'itens':[]
    }
    if 'Id' in infNFe.attrib: dados['chave'] = infNFe.attrib['Id'].replace('NFe', '')
    for det in infNFe.findall('nfe:det', ns):
        prod = det.find('nfe:prod', ns)
        if prod is None: continue
        item = {'codigo_fornecedor':text(prod,'nfe:cProd',ns),'ean':text(prod,'nfe:cEAN',ns),'descricao':text(prod,'nfe:xProd',ns),'ncm':text(prod,'nfe:NCM',ns),
            'cfop':text(prod,'nfe:CFOP',ns),'unidade':text(prod,'nfe:uCom',ns),'quantidade':parse_decimal(text(prod,'nfe:qCom',ns)),'marca': '',
            'valor_unitario':parse_decimal(text(prod,'nfe:vUnCom',ns)),'subtotal':parse_decimal(text(prod,'nfe:vProd',ns)),'desconto':parse_decimal(text(prod,'nfe:vDesc',ns,'0')),
        }
        dados['itens'].append(item)
    return dados

def parse_data_xml_para_input(data_str):
    if not data_str: return ''
    try:
        if 'T' in data_str: return datetime.fromisoformat(data_str[:19]).date().isoformat()
        return datetime.strptime(data_str[:10], '%Y-%m-%d').date().isoformat()
    except Exception: return ''

def to_decimal(valor, default="0.00"):
    try: return Decimal(str(valor or default).replace(",", "."))
    except (InvalidOperation, ValueError, TypeError): return Decimal(default)

def formatar_data_br(data_iso):
    if not data_iso: return ""
    try:
        dt = datetime.fromisoformat(data_iso.replace("Z", "+00:00"))
        return dt.strftime("%d/%m/%Y %H:%M")
    except: return ""

def formatar_data_input(data_iso):
    if not data_iso: return ""
    try:
        dt = datetime.fromisoformat(data_iso.replace("Z", "+00:00"))
        return dt.strftime("%Y-%m-%d")
    except: return ""

@login_required
@require_POST
def ler_xml_entrada(request):
    empresa = request.user.empresa
    arquivo = request.FILES.get("xml")
    if not arquivo: return JsonResponse({"ok": False, "erro": "Arquivo XML não enviado."}, status=400)
    try:
        tree = ET.parse(arquivo)
        root = tree.getroot()
        ns = {"nfe": "http://www.portalfiscal.inf.br/nfe"}
        ide = root.find(".//nfe:ide", ns)
        emit = root.find(".//nfe:emit", ns)
        total = root.find(".//nfe:total/nfe:ICMSTot", ns)
        infNFe = root.find(".//nfe:infNFe", ns)
        chNFe = root.find(".//nfe:protNFe/nfe:infProt/nfe:chNFe", ns)
        dh_emi = get_text(ide, "nfe:dhEmi", ns)
        valor_total_nota = to_decimal(get_text(total, "nfe:vNF", ns))
        fornecedor_doc = somente_numeros(get_text(emit, "nfe:CNPJ", ns) or get_text(emit, "nfe:CPF", ns))
        fornecedor = Fornecedor.objects.filter(empresa=empresa, cpf_cnpj=fornecedor_doc).first()
        itens_payload = []
        for det in root.findall(".//nfe:det", ns):
            prod = det.find("nfe:prod", ns)
            if prod is None: continue
            codigo_fornecedor = get_text(prod, "nfe:cProd", ns)
            descricao = get_text(prod, "nfe:xProd", ns)
            unidade = get_text(prod, "nfe:uCom", ns)
            ean = get_text(prod, "nfe:cEAN", ns)
            ncm = get_text(prod, "nfe:NCM", ns)
            cfop = get_text(prod, "nfe:CFOP", ns)
            cest = get_text(prod, "nfe:CEST", ns)
            info_adicional = get_text(det, "nfe:infAdProd", ns)
            quantidade = to_decimal(get_text(prod, "nfe:qCom", ns))
            valor_unitario = to_decimal(get_text(prod, "nfe:vUnCom", ns))
            subtotal = to_decimal(get_text(prod, "nfe:vProd", ns))
            desconto = to_decimal(get_text(prod, "nfe:vDesc", ns, "0"))
            produto_vinculado = None
            if fornecedor and codigo_fornecedor:
                vinculo = ProdutoFornecedor.objects.filter(empresa=empresa, fornecedor=fornecedor, codigo_fornecedor=codigo_fornecedor).select_related("produto").first()
                if vinculo: produto_vinculado = vinculo.produto
            if not produto_vinculado and ean and ean not in ["SEM GTIN", "SEMGTIN"]:
                cod_obj = CodigoProduto.objects.filter(empresa=empresa, codigo=ean).select_related("produto").first()
                if cod_obj: produto_vinculado = cod_obj.produto
            candidatos_ids = set()
            if ean and ean not in ["SEM GTIN", "SEMGTIN"]:
                candidatos_ids.update(CodigoProduto.objects.filter(empresa=empresa, codigo=ean).values_list("produto_id", flat=True))
            if descricao:
                trecho = descricao[:30]
                candidatos_ids.update(Produto.objects.filter(empresa=empresa).filter(Q(desc_prod__icontains=trecho) |
                    Q(desc_normalizado__icontains=trecho.lower())).values_list("id", flat=True)[:10])
            candidatos = list(Produto.objects.filter(empresa=empresa, id__in=candidatos_ids).values("id", "desc_prod")[:10])
            itens_payload.append({"codigo_fornecedor":codigo_fornecedor,"descricao":descricao,"unidade":unidade,"ncm":ncm,"cfop":cfop,"cest":cest,"info_adicional":info_adicional,
                "ean":ean,"quantidade":form_decimal_en(quantidade),"valor_unitario":form_decimal_en(valor_unitario),"desconto":form_decimal_en(desconto),"candidatos":candidatos,
                "subtotal":form_decimal_en(subtotal),"produto_vinculado":{"id":produto_vinculado.codigo,"descricao":produto_vinculado.desc_prod} if produto_vinculado else None,
            })
        cobranca = None
        cobr = root.find(".//nfe:cobr", ns)
        if cobr is not None:
            fat = cobr.find("nfe:fat", ns)
            duplicatas = []
            for dup in cobr.findall("nfe:dup", ns):
                duplicatas.append({"numero":get_text(dup,"nfe:nDup",ns),"vencimento":get_text(dup,"nfe:dVenc",ns),"valor":form_decimal_en(to_decimal(get_text(dup,"nfe:vDup",ns))),})
            cobranca = {
                "fat_numero":get_text(fat,"nfe:nFat",ns) if fat else "","fat_valor":form_decimal_en(to_decimal(get_text(fat,"nfe:vLiq",ns))) if fat else "0.00","duplicatas":duplicatas,
            }
        return JsonResponse({ "ok": True,
            "nota":{"numero":get_text(ide,"nfe:nNF",ns),"serie":get_text(ide,"nfe:serie",ns),"data_emissao":formatar_data_br(dh_emi),"data_emissao_input":formatar_data_input(dh_emi),
                "nat_op":get_text(ide,"nfe:natOp",ns),"modelo":get_text(ide,"nfe:mod",ns),"chave":chNFe.text if chNFe is not None and chNFe.text else (
                    infNFe.attrib.get("Id","").replace("NFe","") if infNFe is not None else ""),"total":form_decimal_en(valor_total_nota),
            },
            "fornecedor":{"id":fornecedor.codigo if fornecedor else None,"existe":bool(fornecedor),"cpf_cnpj":fornecedor_doc,"razao_social":get_text(emit,"nfe:xNome",ns),
                "fantasia":get_text(emit,"nfe:xFant",ns),"ie":get_text(emit,"nfe:IE",ns),},"itens":itens_payload,"cobranca":cobranca
        })
    except Exception as e: return JsonResponse({"ok": False, "erro": f"Erro ao ler XML: {str(e)}"}, status=400)

def get_text(node, path, ns, default=""):
    el = node.find(path, ns)
    return el.text.strip() if el is not None and el.text else default

def get_or_create_estado(empresa, uf_sigla):
    if not uf_sigla: return None
    return Estado.objects.filter(empresa=empresa, nome_estado__iexact=uf_sigla).first()

def get_or_create_cidade(empresa, nome_cidade):
    if not nome_cidade: return None
    cidade = Cidade.objects.filter(empresa=empresa, nome_cidade__iexact=nome_cidade).first()
    if cidade: return cidade
    return Cidade.objects.create(empresa=empresa, nome_cidade=nome_cidade.upper())

def get_or_create_bairro(empresa, nome_bairro):
    if not nome_bairro: return None
    bairro = Bairro.objects.filter(empresa=empresa, nome_bairro__iexact=nome_bairro).first()
    if bairro: return bairro
    return Bairro.objects.create(empresa=empresa, nome_bairro=nome_bairro.upper())

@login_required
@require_POST
def criar_fornecedor_por_xml(request):
    erros = []
    empresa = request.user.empresa
    arquivo = request.FILES.get("xml")
    if not arquivo:
        erros.append("XML não enviado.")
        return JsonResponse({"ok": False, "erro": erros}, status=400)
    try:
        with transaction.atomic():
            tree = ET.parse(arquivo)
            root = tree.getroot()
            ns = {"nfe": "http://www.portalfiscal.inf.br/nfe"}
            emit = root.find(".//nfe:emit", ns)
            ender = emit.find("nfe:enderEmit", ns) if emit is not None else None
            cpf_cnpj = somente_numeros(get_text(emit, "nfe:CNPJ", ns) or get_text(emit, "nfe:CPF", ns))
            ie = get_text(emit, "nfe:IE", ns)
            razao_social = get_text(emit, "nfe:xNome", ns)
            fantasia = get_text(emit, "nfe:xFant", ns) or razao_social
            endereco = get_text(ender, "nfe:xLgr", ns)
            numero = get_text(ender, "nfe:nro", ns) or "S/N"
            bairro_nome = get_text(ender, "nfe:xBairro", ns)
            cidade_nome = get_text(ender, "nfe:xMun", ns)
            estado_nome = get_text(ender, "nfe:UF", ns)
            cep = somente_numeros(get_text(ender, "nfe:CEP", ns))
            tel = somente_numeros(get_text(ender, "nfe:fone", ns))
            if not cpf_cnpj or not razao_social:
                erros.append("XML sem CNPJ/CPF ou razão social do fornecedor.")
                return JsonResponse({"ok": False, "erro": erros}, status=400)
            fornecedor = Fornecedor.objects.filter(empresa=empresa, cpf_cnpj=cpf_cnpj).first()
            if fornecedor: return JsonResponse({"ok": True, "fornecedor": {"id": fornecedor.codigo, "nome": fornecedor.razao_social or fornecedor.fantasia, "ja_existia": True}})
            estado = get_or_create_estado(empresa, estado_nome)
            cidade = get_or_create_cidade(empresa, cidade_nome)
            bairro = get_or_create_bairro(empresa, bairro_nome)
            fornecedor = Fornecedor.objects.create(empresa=empresa,situacao="Ativo",pessoa="Jurídica" if len(cpf_cnpj) == 14 else "Física",cpf_cnpj=cpf_cnpj,ie=ie or None,
                razao_social=razao_social,fantasia=fantasia,endereco=endereco,cep=cep,numero=numero,bairro=bairro,cidade=cidade,uf=estado,complem="",tel=tel,email="",dt_reg=date.today()
            )
            registrar_log(request, "CRIAR", "Fornecedor", fornecedor.fantasia, f"Adicionou o fornecedor: {fornecedor.codigo} - {fornecedor.fantasia} por meio de Entrada de XML de NF-e",
                fornecedor.id, gerar_alteracoes(obj_novo=fornecedor)
            )
            return JsonResponse({"ok": True, "fornecedor": {"id": fornecedor.codigo, "nome": fornecedor.razao_social or fornecedor.fantasia, "ja_existia": False}})
    except ObjectDoesNotExist:
        erros.append("<i class='fa-solid fa-xmark'></i> Objeto não encontrado!")
    except IntegrityError as e:
        detalhe = str(e.__cause__ if e.__cause__ else e)
        erros.append(f"<i class='fa-solid fa-xmark'></i> Erro de integridade: {detalhe}")
    except DatabaseError as e:
        erros.append(f"<i class='fa-solid fa-xmark'></i> Erro de banco: {str(e)}")
    except ValueError as e:
        erros.append(f"<i class='fa-solid fa-xmark'></i> {str(e)}")
    except Exception as e:
        erros.append(f"<i class='fa-solid fa-xmark'></i> Erro inesperado: {str(e)}")
    return JsonResponse({"ok": False, "erro": f"Erro ao criar fornecedor: {erros}"}, status=400)

@login_required
@require_POST
def criar_produto_por_xml(request):
    erros = []
    empresa = request.user.empresa
    try: body = json.loads(request.body)
    except json.JSONDecodeError:
        erros.append("JSON inválido.")
        return JsonResponse({"ok": False, "erro": erros}, status=400)
    try:
        with transaction.atomic():
            fornecedor_id = body.get("fornecedor_id")
            produto_existente_id = body.get("produto_existente_id")
            grupo_id = body.get("grupo_id")
            marca_id = body.get("marca_id")
            unidade_id = body.get("unidade_id")
            tp_prod = (body.get("tp_prod") or "Principal").strip()
            descricao = (body.get("descricao", "") or "").strip()
            unidade = (body.get("unidade", "") or "").strip()
            ean = (body.get("ean", "") or "").strip()
            codigo_fornecedor = (body.get("codigo_fornecedor", "") or "").strip()
            descricao_fornecedor = (body.get("descricao_fornecedor", "") or descricao).strip()
            fornecedor = None
            if fornecedor_id: fornecedor = Fornecedor.objects.filter(codigo=fornecedor_id, empresa=empresa).first()
            grupo = None
            if grupo_id: grupo = Grupo.objects.filter(codigo=grupo_id, empresa=empresa).first()
            marca = None
            if marca_id: marca = Marca.objects.filter(codigo=marca_id, empresa=empresa).first()
            unidade = None
            if unidade_id: unidade = Unidade.objects.filter(codigo=unidade_id, empresa=empresa).first()
            if not descricao and not produto_existente_id:
                erros.append("Descrição do produto obrigatória.")
                return JsonResponse({"ok": False, "erro": erros}, status=400)
            if produto_existente_id:
                try: produto = Produto.objects.get(codigo=produto_existente_id, empresa=empresa)
                except Produto.DoesNotExist:
                    erros.append("Produto selecionado não encontrado.")
                    return JsonResponse({"ok": False, "erro": erros}, status=404)
                if ean and ean not in ["SEM GTIN", "SEMGTIN"]: CodigoProduto.objects.get_or_create(empresa=empresa, codigo=ean, defaults={"produto": produto})
                if fornecedor and codigo_fornecedor:
                    ProdutoFornecedor.objects.update_or_create(empresa=empresa,fornecedor=fornecedor,codigo_fornecedor=codigo_fornecedor,defaults={
                        "produto":produto,"descricao_fornecedor": descricao_fornecedor})
                return JsonResponse({"ok": True, "produto": {"id": produto.codigo, "descricao": produto.desc_prod, "ja_existia": True,} })
            produto = None
            if ean and ean not in ["SEM GTIN", "SEMGTIN"]:
                codigo_obj = CodigoProduto.objects.filter(empresa=empresa, codigo=ean).select_related("produto").first()
                if codigo_obj: produto = codigo_obj.produto
            if not produto:
                produto=Produto.objects.create(empresa=empresa,desc_prod=descricao,grupo=grupo,unidProd=unidade,marca=marca,
                    tp_prod=tp_prod if tp_prod in ["Principal", "Adicional"] else "Principal",situacao="Ativo", vl_compra=Decimal("0.00"), estoque_prod=Decimal("0.00"))
                ja_existia = False
                registrar_log(request, "CRIAR", "Produto", produto.desc_prod, f"Adicionou o produto: {produto.codigo} - {produto.desc_prod} por meio de Entrada de XML de NF-e",
                    produto.id, gerar_alteracoes(obj_novo=produto)
                )
            else: ja_existia = True
            if ean and ean not in ["SEM GTIN", "SEMGTIN"]: CodigoProduto.objects.get_or_create(empresa=empresa, codigo=ean, defaults={"produto": produto})
            if fornecedor and codigo_fornecedor:
                ProdutoFornecedor.objects.update_or_create(empresa=empresa,fornecedor=fornecedor,codigo_fornecedor=codigo_fornecedor,defaults={
                    "produto": produto, "descricao_fornecedor": descricao_fornecedor})
            return JsonResponse({"ok": True, "produto": {"id": produto.codigo, "descricao": produto.desc_prod, "ja_existia": ja_existia,}})
    except ObjectDoesNotExist:
        erros.append("<i class='fa-solid fa-xmark'></i> Objeto não encontrado!")
    except IntegrityError as e:
        detalhe = str(e.__cause__ if e.__cause__ else e)
        erros.append(f"<i class='fa-solid fa-xmark'></i> Erro de integridade: {detalhe}")
    except DatabaseError as e:
        erros.append(f"<i class='fa-solid fa-xmark'></i> Erro de banco: {str(e)}")
    except ValueError as e:
        erros.append(f"<i class='fa-solid fa-xmark'></i> {str(e)}")
    except Exception as e:
        erros.append(f"<i class='fa-solid fa-xmark'></i> Erro inesperado: {str(e)}")
    return JsonResponse({"ok": False, "erro": erros}, status=400)

@login_required
@require_POST
def criar_produtos_em_massa(request):
    erros = []
    empresa = request.user.empresa
    try: body = json.loads(request.body)
    except json.JSONDecodeError:
        erros.append("JSON inválido.")
        return JsonResponse({"ok": False, "erro": erros}, status=400)
    produtos = body.get("produtos", [])
    if not produtos:
        erros.append("Nenhum produto enviado.")
        return JsonResponse({"ok": False, "erro": erros}, status=400)
    try:
        with transaction.atomic():
            resultados = []
            for item in produtos:
                fornecedor_id = item.get("fornecedor_id")
                grupo_id = item.get("grupo_id")
                marca_id = item.get("marca_id")
                unidade_id = item.get("unidade_id")
                tp_prod = (item.get("tp_prod") or "Principal").strip()
                descricao = (item.get("descricao") or "").strip()
                ean = (item.get("ean") or "").strip()
                codigo_fornecedor = (item.get("codigo_fornecedor") or "").strip()
                descricao_fornecedor = (item.get("descricao_fornecedor") or descricao).strip()
                fornecedor = Fornecedor.objects.filter(codigo=fornecedor_id, empresa=empresa).first() if fornecedor_id else None
                grupo = Grupo.objects.filter(codigo=grupo_id, empresa=empresa).first() if grupo_id else None
                marca = Marca.objects.filter(codigo=marca_id, empresa=empresa).first() if marca_id else None
                unidade = Unidade.objects.filter(codigo=unidade_id, empresa=empresa).first() if unidade_id else None
                produto = None
                # 🔎 tenta achar pelo EAN
                if ean and ean not in ["SEM GTIN", "SEMGTIN"]:
                    codigo_obj = CodigoProduto.objects.filter(empresa=empresa, codigo=ean).select_related("produto").first()
                    if codigo_obj: produto = codigo_obj.produto
                # 🆕 cria produto se não existir
                if not produto:
                    produto = Produto.objects.create(empresa=empresa, desc_prod=descricao, grupo=grupo, unidProd=unidade, marca=marca,
                        tp_prod=tp_prod if tp_prod in ["Principal", "Adicional"] else "Principal", situacao="Ativo", vl_compra=Decimal("0.00"), estoque_prod=Decimal("0.00"))
                    ja_existia = False
                    registrar_log(request, "CRIAR", "Produto", produto.desc_prod, f"Adicionou o produto: {produto.codigo} - {produto.desc_prod} por meio de Entrada de XML de NF-e",
                        produto.id, gerar_alteracoes(obj_novo=produto)
                    )
                else:
                    ja_existia = True
                # 🔗 EAN
                if ean and ean not in ["SEM GTIN", "SEMGTIN"]: CodigoProduto.objects.get_or_create(empresa=empresa, codigo=ean, defaults={"produto": produto})
                # 🔗 fornecedor
                if fornecedor and codigo_fornecedor:
                    ProdutoFornecedor.objects.update_or_create(empresa=empresa, fornecedor=fornecedor, codigo_fornecedor=codigo_fornecedor, defaults={
                        "produto": produto, "descricao_fornecedor": descricao_fornecedor})
                resultados.append({"idx": item.get("idx"), "produto": {"id": produto.codigo, "descricao": produto.desc_prod, "ja_existia": ja_existia}})
            return JsonResponse({"ok": True, "resultados": resultados})
    except ObjectDoesNotExist:
        erros.append("<i class='fa-solid fa-xmark'></i> Objeto não encontrado!")
    except IntegrityError as e:
        detalhe = str(e.__cause__ if e.__cause__ else e)
        erros.append(f"<i class='fa-solid fa-xmark'></i> Erro de integridade: {detalhe}")
    except DatabaseError as e:
        erros.append(f"<i class='fa-solid fa-xmark'></i> Erro de banco: {str(e)}")
    except ValueError as e:
        erros.append(f"<i class='fa-solid fa-xmark'></i> {str(e)}")
    except Exception as e:
        erros.append(f"<i class='fa-solid fa-xmark'></i> Erro inesperado: {str(e)}")
    return JsonResponse({"ok": False, "erro": erros}, status=400)

def montar_produtos_post(post_data):
    produtos_dict = {}
    for key, value in post_data.items():
        m_prod = re.match(r"^produtos\[(\d+)\]\[(codigo|produto|quantidade|estoque|preco_unitario|desconto|codigo_fornecedor|descricao_fornecedor)\]$", key)
        m_tab = re.match(r"^produtos\[(\d+)\]\[tabelas\]\[(\d+)\]\[(tabela_id|tabela_nome|margem|valor)\]$", key)
        if m_prod:
            idx, campo = m_prod.groups()
            if idx not in produtos_dict: produtos_dict[idx] = {"tabelas": {}}
            produtos_dict[idx][campo] = value
        elif m_tab:
            idx, tab_idx, campo = m_tab.groups()
            if idx not in produtos_dict: produtos_dict[idx] = {"tabelas": {}}
            if tab_idx not in produtos_dict[idx]["tabelas"]: produtos_dict[idx]["tabelas"][tab_idx] = {}
            produtos_dict[idx]["tabelas"][tab_idx][campo] = value
    return produtos_dict

@login_required
def gerar_danfe(request, codigo):
    entrada = get_object_or_404(Entrada, codigo=codigo, empresa=request.user.empresa)
    api = settings.MEU_DANFE_API_KEY
    if not entrada.xml_nfe:
        return JsonResponse({"ok": False, "erro": "XML não disponível para esta entrada."}, status=404)
    try:
        with entrada.xml_nfe.open('rb') as f:
            xml_bytes = f.read()
        resp = requests.post(settings.MEU_DANFE_URL, headers={'accept': 'application/json', 'Api-Key': api, 'Content-Type': 'text/plain',}, data=xml_bytes, timeout=30,)
        if resp.status_code != 200:
            try: detalhe = resp.json()
            except Exception: detalhe = resp.text
            return JsonResponse({"ok": False, "erro": "Erro ao gerar DANFE.", "detalhe": detalhe}, status=502)
        # ── Decodifica o PDF em base64 retornado pela API ────────────────
        try:
            payload = resp.json()
            pdf_bytes = base64.b64decode(payload['data'])
        except (ValueError, KeyError) as e: return JsonResponse({"ok": False, "erro": f"Resposta inesperada da API: {str(e)}"}, status=502)
        nome_arquivo = f"danfe_{entrada.chave_acesso or entrada.numeracao}.pdf"
        return HttpResponse(pdf_bytes, content_type='application/pdf', headers={'Content-Disposition': f'inline; filename="{nome_arquivo}"'},)
    except requests.Timeout: return JsonResponse({"ok": False, "erro": "Timeout ao conectar com o Meu Danfe."}, status=504)
    except Exception as e: return JsonResponse({"ok": False, "erro": f"Erro inesperado: {str(e)}"}, status=500)

@verifica_alguma_permissao('entradas.add_entrada', 'entradas.change_entrada', 'entradas.delete_entrada')
@login_required
def add_entrada(request):
    error_messages = []
    if not request.user.has_perm('entradas.add_entrada'):
        messages.info(request, 'Você não tem permissão para adicionar entradas de NF/Pedidos.')
        return redirect('/entradas/lista/')
    empresa = request.user.empresa
    if request.method != 'POST':
        form = EntradaForm(empresa=empresa, user=request.user)
        return render(request, 'entradas/add.html', {'form': form, 'error_messages': error_messages})
    form = EntradaForm(data=request.POST, files=request.FILES, empresa=empresa, user=request.user)
    if not form.is_valid():
        for field in form:
            for error in field.errors:
                error_messages.append(f"<i class='fa-solid fa-xmark'></i> Campo ({field.label}): {error}")
        return render(request, 'entradas/add.html', {'form': form, 'error_messages': error_messages})
    try:
        with transaction.atomic():
            entrada = form.save(commit=False)
            if entrada.fornecedor and entrada.fornecedor.empresa != empresa: return HttpResponseForbidden()
            if entrada.vinc_fil and entrada.vinc_fil.empresa != empresa: return HttpResponseForbidden()
            if entrada.tipo == "Nota Fiscal" and entrada.fornecedor:
                ja_existe = Entrada.objects.filter(empresa=empresa,fornecedor=entrada.fornecedor,numeracao=entrada.numeracao,tipo=entrada.tipo,).exclude(situacao="Cancelada").first()
                if ja_existe:
                    error_messages.append(
                        f"<i class='fa-solid fa-xmark'></i> A {ja_existe.tipo} nº {ja_existe.numeracao} do fornecedor "
                        f"{entrada.fornecedor.fantasia} já existe no sistema (situação: {ja_existe.situacao})."
                    )
                    transaction.set_rollback(True)
                    return render(request, 'entradas/add.html', {'form': form, 'error_messages': error_messages})
            entrada.empresa = empresa
            entrada.save()
            # ✅ NOVO: salva o XML se veio
            xml_file = request.FILES.get('xml_nfe')
            if xml_file:
                entrada.xml_nfe.save(f"Emp {entrada.empresa.fantasia} - nfe_{entrada.chave_acesso or entrada.numeracao}.xml", xml_file, save=True)
            cobranca = request.POST.get("cobranca_json")
            tp_cob = entrada.vinc_fil.tp_conta.descricao
            num_tp_cob = entrada.vinc_fil.tp_conta.codigo
            if cobranca:
                try:
                    cobranca = json.loads(cobranca)
                    for ordem, dup in enumerate(cobranca.get("duplicatas", []), start=1):
                        CobrancaEntrada.objects.create(entrada=entrada,num_tp_conta=num_tp_cob,tp_conta=tp_cob,ordem=ordem,numero=dup.get("numero",""),
                            vencimento=datetime.strptime(dup["vencimento"], "%Y-%m-%d").date(), valor=parse_decimal(dup["valor"]),
                        )
                except Exception as e: messages.warning(request, f"Não foi possível importar as cobranças do XML: {e}")
            produtos_dict = montar_produtos_post(request.POST)
            for dados in produtos_dict.values():
                try: produto = Produto.objects.get(codigo=dados.get("codigo"), empresa=empresa)
                except Produto.DoesNotExist:
                    messages.warning(request, f"Produto {dados.get('produto')} não encontrado e foi ignorado.")
                    continue
                estoque = Estoque.objects.filter(codigo=dados.get("estoque"), empresa=empresa).first()
                if not estoque: raise ValueError(f"Estoque inválido para o produto {dados.get('produto')}.")
                ep = EntradaProduto.objects.create(entrada=entrada,produto=produto,estoque=estoque,quantidade=parse_decimal(dados.get("quantidade")),preco_unitario=parse_decimal(dados.get("preco_unitario")),
                    desconto=parse_decimal(dados.get("desconto")),pr_compra_ant=produto.vl_compra or Decimal("0.00"),
                )
                cod_forn = (dados.get("codigo_fornecedor") or "").strip()
                if entrada.fornecedor and cod_forn:
                    ProdutoFornecedor.objects.update_or_create(
                        empresa=empresa,
                        fornecedor=entrada.fornecedor,
                        codigo_fornecedor=cod_forn,
                        defaults={
                            "produto": produto,
                            "descricao_fornecedor": ((dados.get("descricao_fornecedor") or produto.desc_prod).strip())[:255],
                        },
                    )
                for tab in dados.get("tabelas", {}).values():
                    tabela_id = tab.get("tabela_id")
                    if not tabela_id: continue
                    try: tabela = TabelaPreco.objects.get(codigo=tabela_id, empresa=empresa)
                    except TabelaPreco.DoesNotExist:
                        messages.warning(request, f"Tabela {tabela_id} não encontrada para o produto {dados.get('produto')}.")
                        continue
                    try: valor = parse_decimal(tab.get("valor"))
                    except Exception: valor = Decimal('0.00')
                    try: margem = parse_decimal(tab.get("margem"))
                    except Exception: margem = Decimal('0.00')
                    EntradaProdutoTabela.objects.create(entrada_produto=ep, tabela_preco=tabela, margem=margem, valor=valor)
                    ProdutoTabela.objects.update_or_create(produto=produto, tabela=tabela, defaults={"vl_prod": valor, "margem": margem})
            entrada.total = entrada.atualizar_total()
            entrada.save(update_fields=["total"])
            tipo = "NF-e"
            if entrada.tipo == "Pedido": tipo = "Pedido"
            registrar_log(request,"CRIAR",f"Entrada de {tipo}",entrada.numeracao,f"Realizou a entrada de {tipo}: {entrada.numeracao}",entrada.id,gerar_alteracoes(obj_novo=entrada))
            messages.success(request, f'Registro de {entrada.tipo} - {entrada.numeracao} realizado com sucesso!')
            return redirect(f'/entradas/lista/?tp=numeracao&s={entrada.numeracao}')
    except ObjectDoesNotExist:
        error_messages.append("<i class='fa-solid fa-xmark'></i> Objeto não encontrado!")
    except IntegrityError as e:
        import traceback; traceback.print_exc()
        detalhe = str(e.__cause__ if e.__cause__ else e)
        error_messages.append(f"<i class='fa-solid fa-xmark'></i> Erro de integridade: {detalhe}")
    except DatabaseError as e:
        error_messages.append(f"<i class='fa-solid fa-xmark'></i> Erro de banco: {str(e)}")
    except ValueError as e:
        error_messages.append(f"<i class='fa-solid fa-xmark'></i> {str(e)}")
    except Exception as e:
        error_messages.append(f"<i class='fa-solid fa-xmark'></i> Erro inesperado: {str(e)}")
    return render(request, 'entradas/add.html', {'form': form, 'error_messages': error_messages})

@login_required
@transaction.atomic
def att_entrada(request, codigo):
    error_messages = []
    empresa = request.user.empresa
    entrada = get_object_or_404(Entrada, codigo=codigo, empresa=empresa)
    it_old = Entrada.objects.get(codigo=entrada.codigo, empresa=empresa)
    if not request.user.has_perm('entradas.change_entrada'):
        messages.info(request, 'Você não tem permissão para editar entradas de NF/Pedidos.')
        return redirect('/entradas/lista/')
    if entrada.situacao == "Efetivada" and entrada.tipo == "Nota Fiscal":
        messages.warning(request, f'{entrada.tipo} - {entrada.numeracao} já efetivada, impossível alterar!')
        return redirect(f'/entradas/lista/?tp=numeracao&s={entrada.numeracao}')
    if entrada.situacao == "Efetivada" and entrada.tipo == "Pedido":
        messages.warning(request, f'{entrada.tipo} - {entrada.numeracao} já efetivado, impossível alterar!')
        return redirect(f'/entradas/lista/?tp=numeracao&s={entrada.numeracao}')
    if request.method != 'POST':
        form = EntradaForm(instance=entrada, empresa=empresa, user=request.user)
        return render(request, 'entradas/att.html', {'form': form, 'entrada': entrada, 'error_messages': error_messages})
    form = EntradaForm(request.POST, instance=entrada, empresa=request.user.empresa, user=request.user)
    if not form.is_valid():
        for field in form:
            for error in field.errors:
                error_messages.append(f"<i class='fa-solid fa-xmark'></i> Campo ({field.label}): {error}")
        return render(request, 'entradas/att.html', {'form': form, 'entrada': entrada, 'error_messages': error_messages})
    try:
        with transaction.atomic():
            entrada = form.save(commit=False)
            if entrada.fornecedor and entrada.fornecedor.empresa != empresa: return HttpResponseForbidden()
            if entrada.vinc_fil and entrada.vinc_fil.empresa != empresa: return HttpResponseForbidden()
            entrada.empresa = request.user.empresa
            entrada.save()
            tipo = "NF-e"
            if entrada.tipo == "Pedido":
                tipo = "Pedido"
            registrar_log(request, "ALTERAR", "Entrada", entrada.numeracao, f"Alterou a entrada de {tipo}: {entrada.numeracao}", entrada.id, gerar_alteracoes(it_old, entrada))
            next_url = request.POST.get('next') or request.GET.get('next')
            produtos_dict = montar_produtos_post(request.POST)
            itens_ids_mantidos = []
            for dados in produtos_dict.values():
                try: produto = Produto.objects.get(codigo=dados.get("codigo"), empresa=request.user.empresa)
                except Produto.DoesNotExist:
                    messages.warning(request, f"Produto {dados.get('produto')} não encontrado e foi ignorado.")
                    continue
                ep, _ = EntradaProduto.objects.update_or_create(entrada=entrada, produto=produto, estoque=dados.get("estoque"), defaults={
                  "quantidade":parse_decimal(dados.get("quantidade")),"preco_unitario":parse_decimal(dados.get("preco_unitario")),"desconto":parse_decimal(dados.get("desconto"))})
                itens_ids_mantidos.append(ep.codigo)
                tab_ids_mantidas = []
                for tab in dados.get("tabelas", {}).values():
                    tabela_id = tab.get("tabela_id")
                    if not tabela_id: continue
                    try: tabela = TabelaPreco.objects.get(codigo=tabela_id, empresa=empresa)
                    except TabelaPreco.DoesNotExist:
                        messages.warning(request, f"Tabela {tabela_id} não encontrada para o produto {dados.get('produto')}.")
                        continue
                    try: valor = parse_decimal(tab.get("valor"))
                    except Exception: valor = Decimal('0.00')
                    try: margem = parse_decimal(tab.get("margem"))
                    except Exception: margem = Decimal('0.00')
                    ept, _ = EntradaProdutoTabela.objects.update_or_create(entrada_produto=ep, tabela_preco=tabela, defaults={"margem": margem, "valor": valor})
                    tab_ids_mantidas.append(ept.codigo)
                    ProdutoTabela.objects.update_or_create(produto=produto, tabela=tabela, defaults={"vl_prod": valor, "margem": margem})
                EntradaProdutoTabela.objects.filter(entrada_produto=ep, tabela_preco__empresa=empresa).exclude(codigo__in=tab_ids_mantidas).delete()
            EntradaProdutoTabela.objects.filter(entrada_produto__entrada=entrada, entrada_produto__produto__empresa=empresa
            ).exclude(entrada_produto__codigo__in=itens_ids_mantidos).delete()
            EntradaProduto.objects.filter(entrada=entrada, produto__empresa=empresa).exclude(codigo__in=itens_ids_mantidos).delete()
            entrada.total = entrada.atualizar_total()
            entrada.save(update_fields=["total"])
            messages.success(request, f'Registro de {entrada.tipo} - {entrada.numeracao} atualizado com sucesso!')
            if next_url: return redirect(next_url)
            else: return redirect(f'/entradas/lista/?tp=numeracao&s={entrada.numeracao}')
    except ObjectDoesNotExist:
        error_messages.append("<i class='fa-solid fa-xmark'></i> Objeto não encontrado!")
    except IntegrityError as e:
        detalhe = str(e.__cause__ if e.__cause__ else e)
        error_messages.append(f"<i class='fa-solid fa-xmark'></i> Erro de integridade: {detalhe}")
    except DatabaseError as e:
        error_messages.append(f"<i class='fa-solid fa-xmark'></i> Erro de banco: {str(e)}")
    except ValueError as e:
        error_messages.append(f"<i class='fa-solid fa-xmark'></i> {str(e)}")
    except Exception as e:
        error_messages.append(f"<i class='fa-solid fa-xmark'></i> Erro inesperado: {str(e)}")
    return render(request, "entradas/att.html", {"form": form, "entrada": entrada, "produtos": entrada.itens.all(), "error_messages": error_messages})

@login_required
def del_entrada(request, codigo):
    entrada = get_object_or_404(Entrada, codigo=codigo, empresa=request.user.empresa)
    if not request.user.has_perm('entradas.delete_entrada'):
        messages.info(request, 'Você não tem permissão para deletar entradas de NF/Pedidos.')
        return redirect('/entradas/lista/')
    if entrada.situacao == "Efetivada" and entrada.tipo == "Nota Fiscal":
        messages.warning(request, f'{entrada.tipo} - {entrada.numeracao} já efetivada, impossível deletar!')
        return redirect(f'/entradas/lista/?tp=numeracao&s={entrada.numeracao}')
    elif entrada.situacao == "Efetivada" and entrada.tipo == "Pedido":
        messages.warning(request, f'{entrada.tipo} - {entrada.numeracao} já efetivado, impossível deletar!')
        return redirect(f'/entradas/lista/?tp=numeracao&s={entrada.numeracao}')
    if entrada.situacao != 'Pendente':
        messages.warning(request, 'NF/Pedidos só podem ser deletados com status <i>Pendente</i>!')
        return redirect(f'/entradas/lista/?tp=numero&s={entrada.numeracao}')
    try:
        with transaction.atomic():
            tipo = "NF-e"
            if entrada.tipo == "Pedido": tipo = "Pedido"
            registrar_log(request, "EXCLUIR", "Entrada", entrada.numeracao, f"Excluiu a entrada de {tipo}: {entrada.numeracao}", entrada.id, gerar_alteracoes(obj_antigo=entrada))
            entrada.delete()
            messages.success(request, f'Registro de {entrada.tipo} - {entrada.numeracao} deletado com sucesso!')
            return redirect('/entradas/lista/')
    except ObjectDoesNotExist:
        messages.error(request, "<i class='fa-solid fa-xmark'></i> Objeto não encontrado!")
    except IntegrityError as e:
        detalhe = str(e.__cause__ if e.__cause__ else e)
        messages.error(request, f"<i class='fa-solid fa-xmark'></i> Erro de integridade: {detalhe}")
    except DatabaseError as e:
        messages.error(request, f"<i class='fa-solid fa-xmark'></i> Erro de banco: {str(e)}")
    except ValueError as e:
        messages.error(request, f"<i class='fa-solid fa-xmark'></i> {str(e)}")
    except Exception as e:
        messages.error(request, f"<i class='fa-solid fa-xmark'></i> Erro inesperado: {str(e)}")
    return redirect('/entradas/lista/')

@require_POST
@login_required
def efetivar_entrada(request, codigo):
    empresa = request.user.empresa
    entrada = get_object_or_404(Entrada, codigo=codigo, empresa=empresa)
    if not request.user.has_perm('entradas.efetivar_entrada'):
        messages.info(request, 'Você não tem permissão para efetivar entradas de NF/Pedidos.')
        return redirect('/entradas/lista/')
    if entrada.situacao != 'Pendente':
        messages.warning(request, f'Entrada {entrada.numeracao} já foi efetivada antes.')
        return redirect(f'/entradas/lista/?tp=numeracao&s={entrada.numeracao}')
    try:
        with transaction.atomic():
            # ── Parcelas do frontend ─────────────────────────────────────────
            parcelas_json = request.POST.get('parcelas_json', '')
            print("DEBUG parcelas_json:", repr(parcelas_json))
            print("DEBUG POST keys:", list(request.POST.keys()))
            parcelas = []
            if parcelas_json:
                try: parcelas = json.loads(parcelas_json)
                except (json.JSONDecodeError, ValueError): parcelas = []
            # ── Efetiva a entrada ────────────────────────────────────────────
            entrada.situacao = "Efetivada"
            dt_efet = request.POST.get("dt_efet_ent")
            entrada.dt_efet = datetime.strptime(dt_efet, "%d/%m/%Y").date() if dt_efet else timezone.localdate()
            entrada.save()
            tipo_log = "Pedido" if entrada.tipo == "Pedido" else "NF-e"
            registrar_log(request=request, tipo="FATURAR", modulo="Entrada", objeto=entrada.numeracao, descricao=f"Realizou a efetivação da entrada de {tipo_log}: {entrada.numeracao}",
                objeto_id=entrada.id, alteracoes={"Fornecedor":entrada.fornecedor.fantasia,"Nº":entrada.numeracao,"Data de Emissão":entrada.dt_emi.strftime("%d/%m/%Y"),
                    "Data de Efetivação":entrada.dt_efet.strftime("%d/%m/%Y"),
                }
            )
            # ── Atualiza estoque ─────────────────────────────────────────────
            for item in entrada.itens.select_related('produto').all():
                efetivar_item_entrada(item=item, usuario=request.user)
            # ── Gera contas a pagar ──────────────────────────────────────────
            if parcelas:
                # Próximo código sequencial por empresa
                ultimo = (ContaPagar.objects.filter(empresa=empresa).aggregate(m=models.Max('codigo'))['m'] or 0)
                contas_pagar = []
                for i, parc in enumerate(parcelas, start=1):
                    try:
                        valor = (Decimal(str(parc.get('valor', '0'))).quantize(Decimal('0.01')))
                    except Exception:
                        valor = Decimal('0.00')
                    try:
                        dt_venc = datetime.strptime(parc['vencimento'], '%Y-%m-%d').date()
                    except (KeyError, ValueError):
                        dt_venc = timezone.localdate()
                    tp_cobranca = None
                    tp_id = parc.get('num_tp_conta')
                    if tp_id:
                        try:
                            tp_cobranca = TipoCobranca.objects.get(codigo=tp_id, empresa=empresa)
                        except TipoCobranca.DoesNotExist:
                            pass
                    ultimo += 1
                    contas_pagar.append(
                        ContaPagar(codigo=ultimo,empresa=entrada.empresa,filial=entrada.vinc_fil,fornecedor=entrada.fornecedor,entrada=entrada,
                            num_conta=(f"E-{entrada.numeracao}/"f"{len(parcelas):02d}-{i}"),tp_cobranca=tp_cobranca,valor=valor,data_emissao=entrada.dt_efet,data_vencimento=dt_venc,
                            situacao='Aberta',status='Ativo',
                        )
                    )
                ContaPagar.objects.bulk_create(contas_pagar)
            messages.success(request, f'Registro de {entrada.tipo} - {entrada.numeracao} efetivado com sucesso!')
            return redirect(f'/entradas/lista/?tp=numeracao&s={entrada.numeracao}')
    except ObjectDoesNotExist:
        messages.error(request, "<i class='fa-solid fa-xmark'></i> Objeto não encontrado!")
    except IntegrityError as e:
        detalhe = str(e.__cause__ if e.__cause__ else e)
        messages.error(request, f"<i class='fa-solid fa-xmark'></i> Erro de integridade: {detalhe}")
    except DatabaseError as e:
        messages.error(request, f"<i class='fa-solid fa-xmark'></i> Erro de banco: {str(e)}")
    except ValueError as e:
        messages.error(request, f"<i class='fa-solid fa-xmark'></i> {str(e)}")
    except Exception as e:
        messages.error(request, f"<i class='fa-solid fa-xmark'></i> Erro inesperado: {str(e)}")
    return redirect('/entradas/lista/')

@require_POST
@login_required
def cancelar_entrada(request, codigo):
    entrada = get_object_or_404(Entrada,codigo=codigo,empresa=request.user.empresa)
    motivo = request.POST.get("motivo")
    if not request.user.has_perm('entradas.cancelar_entrada'):
        messages.info(request,'Você não tem permissão para cancelar entradas de NF/Pedidos.')
        return redirect('/entradas/lista/')
    try:
        with transaction.atomic():
            if entrada.situacao != 'Efetivada':
                messages.warning(request,f'Entrada {entrada.numeracao} já foi cancelada antes.')
                return redirect(f'/entradas/lista/?tp=numeracao&s={entrada.numeracao}')
            # ── Retira os produtos do estoque ──────────────────────────────
            for item in entrada.itens.select_related('produto','estoque').all():
                cancelar_item_entrada(item=item,usuario=request.user)
                produto = item.produto
                produto.vl_compra = item.pr_compra_ant or Decimal("0")
                produto.save(update_fields=['vl_compra'])
            # ── Cancela a entrada ──────────────────────────────────────────
            entrada.situacao = "Cancelada"
            entrada.motivo = motivo
            entrada.save()
            # ── Registra log ───────────────────────────────────────────────
            tipo = "NF-e"
            if entrada.tipo == "Pedido":
                tipo = "Pedido"
            registrar_log(request=request,tipo="CANCELAR",modulo="Entrada",objeto=entrada.numeracao,descricao=(f"Cancelou a efetivação da entrada de {tipo}: {entrada.numeracao}"),
                objeto_id=entrada.id,alteracoes={"Motivo": entrada.motivo,}
            )
        messages.success(request,f'Registro de {entrada.tipo} - {entrada.numeracao} cancelado com sucesso!')
    except ObjectDoesNotExist:
        messages.error(request,"<i class='fa-solid fa-xmark'></i> ""Objeto não encontrado!")
    except IntegrityError as e:
        detalhe = str(e.__cause__ if e.__cause__ else e)
        messages.error(request,f"<i class='fa-solid fa-xmark'></i> Erro de integridade: {detalhe}")
    except DatabaseError as e:
        messages.error(request,f"<i class='fa-solid fa-xmark'></i> Erro de banco: {str(e)}")
    except ValueError as e:
        messages.error(request,f"<i class='fa-solid fa-xmark'></i> {str(e)}")
    except Exception as e:
        messages.error(request,f"<i class='fa-solid fa-xmark'></i> Erro inesperado: {str(e)}")
    return redirect('/entradas/lista/')