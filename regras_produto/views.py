import re
from django.shortcuts import render, get_object_or_404, redirect
from django.core.paginator import Paginator
from django.contrib import messages
from django.contrib.auth.decorators import login_required
import pandas as pd
from produtos.models import Produto, ProdutoTabela
from .models import RegraProduto, RegraProdutoItem, CondicaoRegraProduto, GrupoRegraProduto, BloqueioRegraProduto
from .forms import RegraProdutoForm, ImportarRegraProdutoForm, RegraProdutoItemForm
import unicodedata
from django.http import JsonResponse, HttpResponse
from util.permissoes import verifica_permissao
import json
from decimal import Decimal, ROUND_UP
from django.views.decorators.http import require_POST
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
import ast
import operator as op
from django.db.models import Q
from django.db import DatabaseError, IntegrityError, transaction
from django.core.exceptions import ObjectDoesNotExist
from util.parse_decimal import parse_decimal
from util.logs import gerar_alteracoes, registrar_log
from django.forms import inlineformset_factory
from tabelas_preco.models import TabelaPreco

ItemFormSet = inlineformset_factory(RegraProduto, RegraProdutoItem, form=RegraProdutoItemForm, extra=0, can_delete=True)

COLUNAS_OBRIGATORIAS = [
    "codigo",
    "descricao",
    "tipo",
]

COLUNAS_PLANILHA = [
    "codigo",
    "descricao",
    "tipo",
    "categoria",
    "grupo_codigo",
    "ordem",
    "formula",
    "ativo",
    "itens_json",
    "condicoes_json",
    "bloqueios_json",
]


def remove_accents(input_str):
    nfkd_form = unicodedata.normalize('NFKD', str(input_str))
    return ''.join(
        c for c in nfkd_form
        if not unicodedata.combining(c)
    )


def json_planilha(valor):
    if valor is None:
        return ""

    return json.dumps(
        valor,
        ensure_ascii=False,
        default=str
    )


def ler_json_planilha(valor, padrao=None):
    if padrao is None:
        padrao = []

    if valor is None or pd.isna(valor):
        return padrao

    if isinstance(valor, (dict, list)):
        return valor

    texto = str(valor).strip()

    if not texto:
        return padrao

    try:
        return json.loads(texto)
    except (json.JSONDecodeError, TypeError):
        raise ValueError("JSON inválido na planilha.")


def converter_booleano(valor):
    if isinstance(valor, bool):
        return valor

    if valor is None or pd.isna(valor):
        return None

    valor = str(valor).strip().upper()

    if valor in ("SIM", "S", "TRUE", "1", "ATIVO"):
        return True

    if valor in ("NÃO", "NAO", "N", "FALSE", "0", "INATIVO"):
        return False

    raise ValueError(f"Valor de situação inválido: {valor}")


def converter_inteiro(valor, padrao=0):
    if valor is None or pd.isna(valor) or str(valor).strip() == "":
        return padrao

    numero = float(valor)

    if not numero.is_integer() or numero < 0:
        raise ValueError(f"Número inteiro inválido: {valor}")

    return int(numero)

@verifica_permissao('regras_produto.view_regraproduto')
@login_required
def baixar_modelo_regras(request):

    wb = Workbook()
    ws = wb.active
    ws.title = "Modelo de Regras"

    ws.append(COLUNAS_PLANILHA)

    exemplo = [
        "001",
        "REGRA DE EXEMPLO",
        "CALCULO",
        "outro",
        "",
        1,
        '{"operacao": "multiplicar", "valor": 1}',
        "Sim",
        "[]",
        '[{"campo":"largura","operador":">","valor":100,"ordem":1}]',
        "[]",
    ]

    ws.append(exemplo)

    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill(
            start_color="343A40",
            end_color="343A40",
            fill_type="solid"
        )

    for coluna in ws.columns:
        ws.column_dimensions[
            coluna[0].column_letter
        ].width = 25

    ws.freeze_panes = "A2"

    response = HttpResponse(
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )

    response["Content-Disposition"] = (
        'attachment; filename="Modelo_Importacao_Regras.xlsx"'
    )

    wb.save(response)

    return response

@verifica_permissao('regras_produto.view_regraproduto')
@login_required
def exportar_regras_produto(request):

    empresa = request.user.empresa

    wb = Workbook()
    ws = wb.active
    ws.title = "Regras de Produto"

    ws.append(COLUNAS_PLANILHA)

    for regra in RegraProduto.objects.filter(
        empresa=empresa
    ).select_related("grupo").prefetch_related(
        "itens__produto",
        "itens__condicoes",
        "condicoes",
        "bloqueios"
    ).order_by("cod_local"):

        itens = []

        for item in regra.itens.all():

            condicoes_item = [
                {
                    "campo": cond.campo,
                    "operador": cond.operador,
                    "valor": cond.valor,
                    "ordem": cond.ordem,
                }
                for cond in item.condicoes.all()
            ]

            itens.append({
                "produto_codigo": item.produto.codigo,
                "formula_qtd": item.formula_qtd,
                "descricao": item.descricao,
                "prioridade": item.prioridade,
                "condicoes": condicoes_item,
            })

        condicoes_regra = [
            {
                "campo": cond.campo,
                "operador": cond.operador,
                "valor": cond.valor,
                "ordem": cond.ordem,
            }
            for cond in regra.condicoes.filter(item__isnull=True)
        ]

        bloqueios = [
            {
                "mensagem": bloqueio.mensagem,
                "ativo": bloqueio.ativo,
            }
            for bloqueio in regra.bloqueios.all()
        ]

        ws.append([
            regra.codigo,
            regra.descricao,
            regra.tipo,
            regra.categoria,
            regra.grupo.codigo if regra.grupo else "",
            regra.ordem,
            json_planilha(regra.formula),
            "Sim" if regra.ativo else "Não",
            json_planilha(itens),
            json_planilha(condicoes_regra),
            json_planilha(bloqueios),
        ])

    # Formatação
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill(
            start_color="343A40",
            end_color="343A40",
            fill_type="solid"
        )
        cell.alignment = Alignment(horizontal="center")

    for coluna in ws.columns:
        largura = max(
            len(str(cell.value or ""))
            for cell in coluna
        )
        ws.column_dimensions[
            coluna[0].column_letter
        ].width = min(max(largura + 3, 15), 60)

    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions

    response = HttpResponse(
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )

    response["Content-Disposition"] = (
        f'attachment; filename="Regras_Produto_Empresa_{empresa.id}.xlsx"'
    )

    wb.save(response)

    return response


def importar_regras_planilha(arquivo, empresa):

    df = pd.read_excel(arquivo, dtype=object)

    # Normaliza os nomes das colunas
    df.columns = [
        str(col).strip().lower()
        for col in df.columns
    ]

    faltando = [
        coluna for coluna in COLUNAS_OBRIGATORIAS
        if coluna not in df.columns
    ]

    if faltando:
        raise ValueError(
            f"Colunas obrigatórias ausentes: {', '.join(faltando)}"
        )

    # Colunas adicionais são opcionais para compatibilidade
    for coluna in COLUNAS_PLANILHA:
        if coluna not in df.columns:
            df[coluna] = None

    erros = []
    registros = []
    codigos_planilha = set()

    tipos_validos = {
        escolha[0]
        for escolha in RegraProduto.Tipo.choices
    }

    categorias_validas = {
        escolha[0]
        for escolha in RegraProduto._meta.get_field("categoria").choices
    }

    operadores_validos = {
        escolha[0]
        for escolha in CondicaoRegraProduto.Operador.choices
    }

    # ==========================================================
    # PRIMEIRA ETAPA: VALIDA TODA A PLANILHA
    # ==========================================================

    for indice, row in df.iterrows():

        linha = indice + 2

        try:
            codigo = str(row["codigo"]).strip().upper()
            descricao = str(row["descricao"]).strip()
            tipo = str(row["tipo"]).strip().upper()

            if not codigo or codigo.lower() == "nan":
                raise ValueError("Código não informado.")

            if not descricao or descricao.lower() == "nan":
                raise ValueError("Descrição não informada.")

            if tipo not in tipos_validos:
                raise ValueError(
                    f"Tipo inválido: {tipo}. "
                    f"Tipos aceitos: {', '.join(sorted(tipos_validos))}."
                )

            if codigo in codigos_planilha:
                raise ValueError(
                    f"Código duplicado na planilha: {codigo}."
                )

            codigos_planilha.add(codigo)

            # Categoria
            categoria = row["categoria"]

            if (
                categoria is None
                or pd.isna(categoria)
                or str(categoria).strip() == ""
            ):
                categoria = "outro"
            else:
                categoria = str(categoria).strip().lower()

            if categoria not in categorias_validas:
                raise ValueError(
                    f"Categoria inválida: {categoria}."
                )

            # Grupo
            grupo_codigo = row["grupo_codigo"]

            if (
                grupo_codigo is not None
                and not pd.isna(grupo_codigo)
            ):
                grupo_codigo = str(grupo_codigo).strip().upper()
            else:
                grupo_codigo = ""

            grupo = None

            if grupo_codigo:
                grupo = GrupoRegraProduto.objects.filter(
                    empresa=empresa,
                    codigo=grupo_codigo
                ).first()

            # Ordem
            ordem = converter_inteiro(row["ordem"])

            # Ativo
            ativo = converter_booleano(row["ativo"])

            if ativo is None:
                ativo = True

            # Fórmula
            formula_valor = row["formula"]

            if (
                formula_valor is None
                or pd.isna(formula_valor)
                or str(formula_valor).strip() == ""
            ):
                formula = None
            else:
                formula = ler_json_planilha(formula_valor)

            # Itens
            itens = ler_json_planilha(
                row["itens_json"],
                padrao=[]
            )

            # Condições da regra
            condicoes = ler_json_planilha(
                row["condicoes_json"],
                padrao=[]
            )

            # Bloqueios
            bloqueios = ler_json_planilha(
                row["bloqueios_json"],
                padrao=[]
            )

            if not isinstance(itens, list):
                raise ValueError(
                    "itens_json precisa ser uma lista JSON."
                )

            if not isinstance(condicoes, list):
                raise ValueError(
                    "condicoes_json precisa ser uma lista JSON."
                )

            if not isinstance(bloqueios, list):
                raise ValueError(
                    "bloqueios_json precisa ser uma lista JSON."
                )

            # --------------------------------------------------
            # VALIDAÇÃO DOS ITENS E PRODUTOS
            # --------------------------------------------------

            itens_validos = []

            for item in itens:

                if not isinstance(item, dict):
                    raise ValueError(
                        "Item inválido em itens_json."
                    )

                produto_codigo = str(
                    item.get("produto_codigo", "")
                ).strip()

                if not produto_codigo:
                    raise ValueError(
                        "Existe um item sem código de produto."
                    )

                produto = Produto.objects.filter(
                    empresa=empresa,
                    codigo=produto_codigo
                ).first()

                # Produto não encontrado:
                # ignora somente este vínculo.
                # A regra continuará sendo importada.
                if not produto:
                    continue

                item["_produto"] = produto

                condicoes_item = item.get("condicoes", [])

                if not isinstance(condicoes_item, list):
                    raise ValueError(
                        f"Condições inválidas no produto {produto_codigo}."
                    )

                for cond in condicoes_item:

                    if not isinstance(cond, dict):
                        raise ValueError(
                            "Condição de item inválida."
                        )

                    if not cond.get("campo"):
                        raise ValueError(
                            "Campo da condição não informado."
                        )

                    if cond.get("operador") not in operadores_validos:
                        raise ValueError(
                            f"Operador inválido: {cond.get('operador')}."
                        )

                    if "valor" not in cond:
                        raise ValueError(
                            "Valor da condição não informado."
                        )

                itens_validos.append(item)

            # Mantém somente os itens cujos produtos existem
            itens = itens_validos

            # --------------------------------------------------
            # VALIDAÇÃO DAS CONDIÇÕES DA REGRA
            # --------------------------------------------------

            for cond in condicoes:

                if not isinstance(cond, dict):
                    raise ValueError(
                        "Condição da regra inválida."
                    )

                if not cond.get("campo"):
                    raise ValueError(
                        "Campo da condição não informado."
                    )

                if cond.get("operador") not in operadores_validos:
                    raise ValueError(
                        f"Operador inválido: {cond.get('operador')}."
                    )

                if "valor" not in cond:
                    raise ValueError(
                        "Valor da condição não informado."
                    )

            # --------------------------------------------------
            # VALIDAÇÃO DOS BLOQUEIOS
            # --------------------------------------------------

            for bloqueio in bloqueios:

                if not isinstance(bloqueio, dict):
                    raise ValueError(
                        "Bloqueio inválido."
                    )

                if not str(
                    bloqueio.get("mensagem", "")
                ).strip():
                    raise ValueError(
                        "Mensagem do bloqueio não informada."
                    )

            # --------------------------------------------------
            # ARMAZENA OS DADOS VALIDADOS
            # --------------------------------------------------

            registros.append({
                "codigo": codigo,
                "descricao": descricao,
                "tipo": tipo,
                "categoria": categoria,
                "grupo": grupo,
                "grupo_codigo": grupo_codigo,
                "ordem": ordem,
                "formula": formula,
                "ativo": ativo,
                "itens": itens,
                "condicoes": condicoes,
                "bloqueios": bloqueios,
            })

        except Exception as e:
            erros.append(
                f"Linha {linha}: {str(e)}"
            )

    # Se houver qualquer erro de validação, interrompe
    if erros:
        raise ValueError("\n".join(erros))

    # ==========================================================
    # SEGUNDA ETAPA: GRAVAÇÃO ATÔMICA
    # ==========================================================

    with transaction.atomic():

        for dados in registros:

            # --------------------------------------------------
            # LOCALIZA OU CRIA O GRUPO
            # --------------------------------------------------

            grupo = dados["grupo"]

            if not grupo and dados["grupo_codigo"]:

                grupo, _ = GrupoRegraProduto.objects.get_or_create(
                    empresa=empresa,
                    codigo=dados["grupo_codigo"],
                    defaults={
                        "descricao": dados["grupo_codigo"],
                        "ordem": 0,
                        "ativo": True,
                    }
                )

            # --------------------------------------------------
            # CRIA OU ATUALIZA A REGRA
            # --------------------------------------------------

            regra, criada = RegraProduto.objects.update_or_create(
                empresa=empresa,
                codigo=dados["codigo"],
                defaults={
                    "descricao": dados["descricao"],
                    "tipo": dados["tipo"],
                    "categoria": dados["categoria"],
                    "grupo": grupo,
                    "ordem": dados["ordem"],
                    "formula": dados["formula"],
                    "ativo": dados["ativo"],
                }
            )

            # --------------------------------------------------
            # REMOVE OS RELACIONAMENTOS ANTIGOS
            # --------------------------------------------------

            regra.itens.all().delete()
            regra.condicoes.all().delete()
            regra.bloqueios.all().delete()

            # --------------------------------------------------
            # RECRIA OS ITENS E SUAS CONDIÇÕES
            # --------------------------------------------------

            for item_data in dados["itens"]:

                item = RegraProdutoItem.objects.create(
                    regra=regra,
                    produto=item_data["_produto"],
                    formula_qtd=str(
                        item_data.get("formula_qtd", "1")
                    ),
                    descricao=str(
                        item_data.get("descricao", "")
                    ),
                    prioridade=converter_inteiro(
                        item_data.get("prioridade", 0)
                    )
                )

                for cond in item_data.get("condicoes", []):

                    CondicaoRegraProduto.objects.create(
                        item=item,
                        campo=str(cond["campo"]),
                        operador=cond["operador"],
                        valor=cond["valor"],
                        ordem=converter_inteiro(
                            cond.get("ordem", 0)
                        )
                    )

            # --------------------------------------------------
            # CONDIÇÕES DIRETAMENTE VINCULADAS À REGRA
            # --------------------------------------------------

            for cond in dados["condicoes"]:

                CondicaoRegraProduto.objects.create(
                    regra=regra,
                    campo=str(cond["campo"]),
                    operador=cond["operador"],
                    valor=cond["valor"],
                    ordem=converter_inteiro(
                        cond.get("ordem", 0)
                    )
                )

            # --------------------------------------------------
            # BLOQUEIOS
            # --------------------------------------------------

            for bloqueio in dados["bloqueios"]:

                BloqueioRegraProduto.objects.create(
                    regra=regra,
                    mensagem=str(bloqueio["mensagem"]),
                    ativo=converter_booleano(
                        bloqueio.get("ativo", True)
                    )
                )

    return len(registros)


@verifica_permissao('regras_produto.view_regraproduto')
@login_required
def lista_regras(request):

    empresa = request.user.empresa

    if not empresa:
        messages.error(request, "Usuário sem empresa vinculada.")
        return redirect("/")

    if request.method == "POST":

        form = ImportarRegraProdutoForm(
            request.POST,
            request.FILES
        )

        if form.is_valid():

            arquivo = form.cleaned_data["arquivo"]

            try:
                quantidade = importar_regras_planilha(
                    arquivo=arquivo,
                    empresa=empresa
                )

                messages.success(
                    request,
                    f"{quantidade} regra(s) importada(s) com sucesso!"
                )

                return redirect("lista-regras")

            except ValueError as e:
                messages.error(
                    request,
                    f"Erro na importação: {str(e)}"
                )

            except Exception as e:
                messages.error(
                    request,
                    f"Erro inesperado durante a importação: {str(e)}"
                )

        else:
            messages.error(
                request,
                "Verifique o arquivo selecionado."
            )

    else:
        form = ImportarRegraProdutoForm()

    s = request.GET.get("s", "").strip()
    tp = request.GET.get("tp")
    sit = request.GET.get("sit")
    tipo = request.GET.get("tipo")
    reg = request.GET.get("reg", "10")

    regras = RegraProduto.objects.filter(
        empresa=empresa
    ).select_related("grupo")

    if tp == "desc" and s:
        regras = regras.filter(
            descricao__icontains=s
        ).order_by("descricao")

    elif tp == "cod" and s:
        regras = regras.filter(
            codigo__iexact=s
        ).order_by("codigo")

    if sit == "ativo":
        regras = regras.filter(ativo=True)

    elif sit == "inativo":
        regras = regras.filter(ativo=False)

    if tipo == "selecao":
        regras = regras.filter(tipo="SELECAO")

    elif tipo == "calculo":
        regras = regras.filter(tipo="CALCULO")

    elif tipo == "adicional":
        regras = regras.filter(tipo="ADICIONAL")

    elif tipo == "validacao":
        regras = regras.filter(tipo="VALIDACAO")

    if reg == "todos":
        num_pagina = regras.count() or 1
    else:
        try:
            num_pagina = int(reg)
            if num_pagina <= 0:
                num_pagina = 10
        except (ValueError, TypeError):
            num_pagina = 10

    paginator = Paginator(regras, num_pagina)

    regras = paginator.get_page(
        request.GET.get("page")
    )

    context = {
        "regras": regras,
        "form_importacao": form,
        "s": s,
        "tp": tp,
        "sit": sit,
        "tipo": tipo,
        "reg": reg,
    }

    return render(
        request,
        "regras_produto/lista.html",
        context
    )

@login_required
def lista_regras_ajax(request):
    termo_busca = request.GET.get('term') or request.GET.get('q') or ''
    empresa = request.user.empresa
    try:
        if termo_busca.isdigit(): condicao_busca = Q(descricao__icontains=termo_busca) | Q(cod_local=termo_busca)
        else: condicao_busca = Q(descricao__icontains=termo_busca)
        regras = RegraProduto.objects.filter(condicao_busca & Q(empresa=empresa))[:20]
        results = [{'id': regra.cod_local, 'text': f"{regra.codigo}", 'descricao': regra.descricao} for regra in regras]
        return JsonResponse({'results': results})
    except Exception as e: return JsonResponse({'results': [], 'error': str(e)})

from django.db.models import Prefetch

@login_required
def regras_js(request):
    empresa = request.user.empresa
    if not empresa:
        return JsonResponse({}, status=403)
    regras = (RegraProduto.objects.filter(empresa=empresa, ativo=True).prefetch_related(Prefetch("itens", queryset=RegraProdutoItem.objects.prefetch_related("condicoes"))))
    data = {}
    for regra in regras:
        data[regra.codigo] = {
            "tipo": regra.tipo, "categoria": regra.categoria, "formula": regra.formula,
            "itens": [
                {"produto": item.produto_id, "formula_qtd": item.formula_qtd, "descricao": item.descricao, "prioridade": item.prioridade,
                    "condicoes": [{"campo": c.campo, "operador": c.operador, "valor": c.valor, "ordem": c.ordem,} for c in item.condicoes.all()],
                } for item in regra.itens.all()
            ],
        }
    return JsonResponse(data)

OPERADORES = {ast.Add: op.add, ast.Sub: op.sub, ast.Mult: op.mul, ast.Div: op.truediv, ast.Pow: op.pow, ast.USub: op.neg,}
import traceback

def avaliar_expressao_segura(expressao, contexto):
    def avaliar(no):
        if isinstance(no, ast.Num): return Decimal(str(no.n))
        elif isinstance(no, ast.Constant): return Decimal(str(no.value))
        elif isinstance(no, ast.BinOp): return OPERADORES[type(no.op)](avaliar(no.left), avaliar(no.right))
        elif isinstance(no, ast.UnaryOp): return OPERADORES[type(no.op)](avaliar(no.operand))
        elif isinstance(no, ast.Name):
            if no.id in contexto: return Decimal(str(contexto[no.id]))
            raise ValueError(f"Variável não permitida: {no.id}")
        else: raise TypeError(f"Operação não permitida: {type(no)}")
    arvore = ast.parse(expressao, mode='eval')
    return avaliar(arvore.body)

def calcular_expressao_segura(expr, contexto):
    def _eval(node):
        if isinstance(node, ast.Num): return node.n
        elif isinstance(node, ast.Constant): return node.value
        elif isinstance(node, ast.BinOp): return OPERADORES[type(node.op)](_eval(node.left), _eval(node.right))
        elif isinstance(node, ast.UnaryOp): return OPERADORES[type(node.op)](_eval(node.operand))
        elif isinstance(node, ast.Name):
            if node.id in contexto: return float(parse_decimal(contexto[node.id]))
            raise ValueError(f"Variável '{node.id}' não encontrada")
        else: raise TypeError(node)
    tree = ast.parse(expr, mode='eval')
    return _eval(tree.body)

def _avaliar_condicoes(condicoes, contexto):
    def eh_numero(v):
        # Aceita apenas strings que parecem números: "1.5", "1,5", "10", "-3"
        return bool(re.match(r'^-?\d+([.,]\d+)?$', str(v).strip()))
    for c in condicoes:
        campo = c.campo
        operador = c.operador
        valor_cond = c.valor
        valor_ctx = contexto.get(campo)
        if valor_ctx is None:
            return False
        if eh_numero(valor_ctx) and eh_numero(valor_cond):
            v_ctx  = parse_decimal(str(valor_ctx))
            v_cond = parse_decimal(str(valor_cond))
            if operador == "=":
                if v_ctx != v_cond: return False
            elif operador == ">":
                if not (v_ctx > v_cond): return False
            elif operador == "<":
                if not (v_ctx < v_cond): return False
            elif operador == ">=":
                if not (v_ctx >= v_cond): return False
            elif operador == "<=":
                if not (v_ctx <= v_cond): return False
        else:
            # Comparação string
            v_ctx  = str(valor_ctx).strip().lower()
            v_cond = str(valor_cond).strip().lower()
            if operador == "=":
                if v_ctx != v_cond: return False
            elif operador == "IN":
                lista = valor_cond if isinstance(valor_cond, list) else [valor_cond]
                if v_ctx not in [str(x).strip().lower() for x in lista]:
                    return False
            elif operador in (">", "<", ">=", "<="):
                # strings não suportam esses operadores
                return False
    return True

def aplicar_regra_selecao(regra, contexto):
    for item in regra.itens.prefetch_related("condicoes").all().order_by('prioridade'):  # ← prioridade, não ordem
        condicoes = list(item.condicoes.all())
        print(f'Testando item: {item.produto} | condições: {[(c.campo, c.operador, c.valor) for c in condicoes]}')
        if condicoes and not _avaliar_condicoes(condicoes, contexto):
            continue
        try:
            qtd = calcular_expressao_segura(item.formula_qtd or "1", contexto)
            print(f'QTD calculada para {item.produto}: {qtd}')
        except Exception as e:
            print(f'ERRO na fórmula de {item.produto}: {e}')
            qtd = 1
        return item.produto, qtd, item.descricao
    return None, 0, None

def aplicar_regra_calculo(regra, contexto):
    resultado = []
    for item in regra.itens.prefetch_related("condicoes").all():
        condicoes = list(item.condicoes.all())
        if condicoes and not _avaliar_condicoes(condicoes, contexto):
            continue
        try:
            qtd = calcular_expressao_segura(item.formula_qtd or "1", contexto)
        except Exception:
            qtd = 0
        if qtd > 0:
            resultado.append((item.produto, qtd, item.descricao))
    return resultado

@require_POST
@login_required
def aplicar_regras_porta(request):
    try:
        corpo = json.loads(request.body)
        dados = corpo[0] if isinstance(corpo, list) else corpo
        tabela_id = dados.get('tabela_id')
        contexto = dados.get('contexto', {})
        print('CONTEXTO tipo_lamina:', contexto.get('tipo_lamina'))
        print('CONTEXTO completo:', contexto)
        if not tabela_id:
            return JsonResponse({'success': False, 'error': 'Tabela não informada'}, status=400)
        regras = (RegraProduto.objects.filter(empresa=request.user.empresa, ativo=True).prefetch_related("itens__condicoes", "itens__produto"))
        produtos_resultado = []
        for regra in regras:
            if regra.categoria == 'pintura' and not contexto.get('tem_pintura'):
                continue
            # Dentro do loop for regra in regras, no bloco SELECAO:
            if regra.tipo == 'SELECAO':
                produto, qtd, descricao = aplicar_regra_selecao(regra, contexto)
                if produto and qtd > 0:
                    preco = ProdutoTabela.objects.filter(produto=produto, tabela__codigo=tabela_id).first()
                    if not preco:
                        continue
                    item_resultado = {
                        'id': produto.codigo, 'codigo': produto.codigo, 'desc_prod': produto.desc_prod, 'desc_prod_regra': descricao,
                        'unidProd': str(produto.unidProd) if produto.unidProd else '', 'tp_prod': produto.tp_prod, 'vl_compra': float(produto.vl_compra),
                        'vl_unit': float(preco.vl_prod), 'qtd': float(qtd), 'regra_origem': regra.codigo,
                        # ✅ ADICIONE:
                        'especifico': getattr(produto, 'especifico', None), 'espessura_lam': float(produto.espessura_lam) if getattr(produto, 'espessura_lam', None) else None,
                        'peso_m2': float(produto.peso_m2) if getattr(produto, 'peso_m2', None) else None, 'larg_port': float(produto.larg_port) if getattr(produto, 'larg_port', None) else None,
                        'diametro_eixo': float(produto.diametro_eixo) if getattr(produto, 'diametro_eixo', None) else None, 'alt_port': float(produto.alt_port) if getattr(produto, 'alt_port', None) else None,
                    }
                    # Se for regra de testeira, marca para o JS capturar
                    if regra.categoria == 'testeira':
                        item_resultado['is_testeira'] = True
                        item_resultado['tamanho_testeira'] = float(produto.tamanho_testeira) if hasattr(produto, 'tamanho_testeira') else None
                    produtos_resultado.append(item_resultado)
            elif regra.tipo in ('CALCULO', 'QTD'):
                for produto, qtd, descricao in aplicar_regra_calculo(regra, contexto):
                    preco = ProdutoTabela.objects.filter(produto=produto, tabela__codigo=tabela_id).first()
                    if not preco:
                        continue
                    produtos_resultado.append({
                        'id': produto.codigo, 'codigo': produto.codigo, 'desc_prod': produto.desc_prod, 'desc_prod_regra': descricao,
                        'unidProd': produto.unidProd.nome_unidade if produto.unidProd else '', 'tp_prod': produto.tp_prod, 'vl_compra': float(produto.vl_compra),
                        'vl_unit': float(preco.vl_prod), 'qtd': float(qtd), 'regra_origem': regra.codigo,
                        # ✅ ADICIONE:
                        'especifico': getattr(produto, 'especifico', None), 'espessura_lam': float(produto.espessura_lam) if getattr(produto, 'espessura_lam', None) else None,
                        'peso_m2': float(produto.peso_m2) if getattr(produto, 'peso_m2', None) else None,
                        'diametro_eixo': float(produto.diametro_eixo) if getattr(produto, 'diametro_eixo', None) else None,
                    })
        produtos_resultado.sort(key=lambda x: x['desc_prod'])
        contexto_derivado = _calcular_campos_derivados(produtos_resultado, contexto)
        return JsonResponse({'success': True, 'produtos': produtos_resultado, 'campos_derivados': contexto_derivado,})
    except Exception:
        print(traceback.format_exc())
        return JsonResponse({'success': False, 'error': traceback.format_exc()}, status=500)

def _calcular_campos_derivados(produtos_resultado, contexto):
    from regras_produto.models import RegraProduto
    alt_c   = Decimal(str(contexto.get("alt_c") or 0))
    qtd_lam = Decimal(str(contexto.get("qtd_lam") or 0))
    larg_c  = Decimal(str(contexto.get("larg_c") or 0))
    # Busca motor selecionado
    motor_item = next((p for p in produtos_resultado if p.get("regra_origem") == "MOTOR_PESO"), None)
    if motor_item:
        try:
            regra_motor = RegraProduto.objects.get(codigo="MOTOR_PESO")
            tabela_testeiras = (regra_motor.formula or {}).get("testeiras", {})
            desc = (motor_item.get("desc_prod_regra") or motor_item.get("desc_prod") or "").upper()
            for chave, valor in tabela_testeiras.items():
                if chave.upper() in desc:
                    break
        except Exception:
            pass
    return {"qtd_pares_trava": int((qtd_lam / 2).quantize(Decimal("1"), rounding=ROUND_UP)),
        "cortes": {
            "guia": float((alt_c + Decimal("0.05")).quantize(Decimal("0.001"))), "eixo": float(larg_c.quantize(Decimal("0.001"))),
            "soleira": float(larg_c.quantize(Decimal("0.001"))), "tubo": float((alt_c + Decimal("0.20")).quantize(Decimal("0.001"))),
            "perfil": float((alt_c + Decimal("0.10")).quantize(Decimal("0.001"))),
        },
    }

@require_POST
@login_required
def calcular_orcamento(request):
    empresa = request.user.empresa
    try:
        raw_body = json.loads(request.body)
        body = raw_body[0] if isinstance(raw_body, list) else raw_body
        tabela_id = body.get('tabela_id')
        produtos_req = body.get('produtos', [])
        # VALIDA TABELA
        tabela = TabelaPreco.objects.filter(codigo=tabela_id,empresa=empresa).first()
        if not tabela:
            return JsonResponse({'success': False,'error': f'Tabela de preço "{tabela_id}" não encontrada.'}, status=400)
        # PRODUTOS
        ids_originais = list(set(p['id'] for p in produtos_req if 'id' in p))
        produtos_base = Produto.objects.filter(codigo__in=ids_originais,empresa=empresa)
        # PREÇOS DA TABELA SELECIONADA
        precos = {p.produto.codigo: p.vl_prod for p in ProdutoTabela.objects.filter(tabela=tabela,produto__codigo__in=ids_originais,produto__empresa=empresa).select_related('produto')}
        qtd_por_id = {p['id']: p.get('qtd', 1) for p in produtos_req}
        itens_dict = {}
        total_geral = Decimal('0.00')
        for prod in produtos_base:
            qtd = parse_decimal(qtd_por_id.get(prod.codigo, 1))
            vl_unit = precos.get(prod.codigo,Decimal('0.00'))
            total = qtd * vl_unit
            item = itens_dict.setdefault(prod.codigo, {
                    'id': prod.codigo,'desc': prod.desc_prod,'qtd': Decimal('0'),'vl_unit': vl_unit,'total': Decimal('0.00'),'regra_aplicada': None,'especifico': getattr(prod, 'especifico', None),
                    'espessura_lam': float(getattr(prod, 'espessura_lam', 0) or 0),'peso_m2': float(getattr(prod, 'peso_m2', 0) or 0),'diametro_eixo': float(getattr(prod, 'diametro_eixo', 0) or 0),
                }
            )
            item['qtd'] += qtd
            item['total'] += total
        itens_saida = []
        for item in itens_dict.values():
            total_geral += item['total']
            itens_saida.append({'id': item['id'],'desc': item['desc'],'qtd': float(item['qtd']),'vl_unit': float(item['vl_unit']),'total': float(item['total']),'regra_aplicada': item['regra_aplicada'],
                'especifico': item['especifico'],'espessura_lam': item['espessura_lam'],'peso_m2': item['peso_m2'],'diametro_eixo': item['diametro_eixo'],
            })
        return JsonResponse({'success': True,'itens': itens_saida,'total': float(total_geral)})
    except Exception as e:
        return JsonResponse({'success': False,'error': str(e)}, status=500)

def salvar_condicoes_item(item, condicoes_json_str):
    item.condicoes.all().delete()
    if not condicoes_json_str:
        return
    try:
        condicoes = json.loads(condicoes_json_str)
    except (ValueError, TypeError):
        return
    for cond in condicoes:
        campo = cond.get("campo", "").strip()
        operador = cond.get("operador", "").strip()
        valor = cond.get("valor")
        ordem = cond.get("ordem", 0)
        if campo and operador and valor is not None:
            CondicaoRegraProduto.objects.create(regra=item.regra, item=item, campo=campo, operador=operador, valor=valor, ordem=ordem,)

@login_required
def add_regra(request):
    error_messages = []
    empresa = request.user.empresa
    if request.method != 'POST':
        form = RegraProdutoForm(empresa=empresa)
        itens_formset = ItemFormSet(request.POST, prefix='itens', form_kwargs={'empresa': empresa})
        return render(request, 'regras_produto/add.html', {'form': form, "itens_formset": itens_formset, 'error_messages': error_messages})
    form = RegraProdutoForm(request.POST, empresa=empresa)
    if not form.is_valid():
        for field in form:
            for error in field.errors:
                error_messages.append(f"<i class='fa-solid fa-xmark'></i> Campo ({field.label}): {error}")
        return render(request, 'regras_produto/add.html', {'form': form, 'error_messages': error_messages})
    try:
        with transaction.atomic():
            regra = form.save(commit=False)
            regra.empresa = empresa
            regra.save()
            itens_formset = ItemFormSet(request.POST, instance=regra, prefix='itens', form_kwargs={'empresa': empresa})
            if itens_formset.is_valid():
                instances = itens_formset.save()
                for idx, item_instance in enumerate(instances):
                    cond_json = request.POST.get(f"itens-{idx}-condicoes_json", '')
                    salvar_condicoes_item(item_instance, cond_json)
            else:
                raise Exception(itens_formset.errors)
            registrar_log(request, "CRIAR", "Regra de Produto", regra.descricao,
                f"Adicionou a regra: {regra.cod_local} - {regra.descricao}",
                regra.id, gerar_alteracoes(obj_novo=regra)
            )
            messages.success(request, "Regra adicionada com sucesso!")
            return redirect('/regras_produto/lista/?tp=cod&s=' + regra.codigo)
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
    itens_formset = ItemFormSet(request.POST, prefix='itens', form_kwargs={'empresa': empresa})
    return render(request, "regras_produto/add.html", {"form": form, 'error_messages': error_messages, "itens_formset": itens_formset,})


@login_required
def att_regra(request, cod_local):
    error_messages = []
    empresa = request.user.empresa
    if not request.user.has_perm('regras_produto.change_regraproduto'):
        messages.info(request, 'Você não tem permissão para editar regras de produto.')
        return redirect('/regras_produto/lista/')
    regra = get_object_or_404(RegraProduto, cod_local=cod_local, empresa=empresa)
    it_old = RegraProduto.objects.get(cod_local=regra.cod_local, empresa=empresa)
    if request.method != 'POST':
        form = RegraProdutoForm(instance=regra, empresa=empresa)
        itens_formset = ItemFormSet(instance=regra, prefix='itens', form_kwargs={'empresa': empresa})
        for i, item_form in enumerate(itens_formset):
            for field in item_form:
                for erro in field.errors:
                    error_messages.error(request, f"Item {i+1} — '{field.label}': {erro}")
        return render(request, 'regras_produto/att.html', {'form': form, "itens_formset": itens_formset, 'regra': regra, 'error_messages': error_messages})
    form = RegraProdutoForm(request.POST, instance=regra, empresa=empresa)
    if not form.is_valid():
        for field in form:
            for error in field.errors:
                error_messages.append(f"<i class='fa-solid fa-xmark'></i> Campo ({field.label}): {error}")
        return render(request, 'regras_produto/att.html', {'form': form, 'regra': regra, 'error_messages': error_messages})
    try:
        with transaction.atomic():
            regra = form.save()
            itens_formset = ItemFormSet(request.POST, instance=regra, prefix='itens', form_kwargs={'empresa': request.user.empresa})
            if itens_formset.is_valid():
                objs = itens_formset.save(commit=False)
                for obj in objs:
                    obj.regra = regra
                    obj.save()
                for obj in itens_formset.deleted_objects:
                    obj.delete()
                itens_formset.save_m2m()
                instances = objs
                for idx, item_instance in enumerate(instances):
                    cond_json = request.POST.get(f"itens-{idx}-condicoes_json", '')
                    salvar_condicoes_item(item_instance, cond_json)
            else:
                raise Exception(itens_formset.errors)
            registrar_log(request, "ALTERAR", "Regra de Produto", regra.descricao,
                f"Alterou a regra: {regra.cod_local} - {regra.descricao}",
                regra.id, gerar_alteracoes(it_old, regra)
            )
            messages.success(request, "Regra atualizada com sucesso!")
            next_url = request.POST.get("next") or request.GET.get("next")
            if next_url:
                return redirect(next_url)
            return redirect('/regras_produto/lista/?tp=cod&s=' + regra.codigo)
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
    dados = []
    for item in regra.itens.all():
        linha = {"produto_id": item.produto.codigo, "desc_prod": str(item.produto), "qtd_expr": item.formula_qtd}
        cond = {}
        for c in item.condicoes.all():  # ← corrigido: era regra.condicoes, mas CondicaoRegraProduto tem FK pro item
            cond[c.campo] = c.valor
        if cond:
            linha["condicoes"] = cond
        dados.append(linha)
    return render(request, "regras_produto/att.html", {"form": form, "itens_formset": itens_formset, 'error_messages': error_messages})

@login_required
def del_regra(request, cod_local):
    if not request.user.has_perm('regras_produto.delete_regraproduto'):
        messages.info(request, 'Você não tem permissão para deletar regras de produto.')
        return redirect('/regras_produto/lista/')
    try:
        with transaction.atomic():
            e = get_object_or_404(RegraProduto, cod_local=cod_local, empresa=request.user.empresa)
            registrar_log(
                request, "EXCLUIR", "Regra de Produto", e.descricao,
                f"Excluiu a regra de produto: {e.cod_local} - {e.descricao}",
                e.id, gerar_alteracoes(obj_antigo=e)
            )
            e.delete()
            messages.success(request, 'Regra deletada com sucesso!')
            return redirect('/regras_produto/lista/')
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
    return redirect('/regras_produto/lista/')