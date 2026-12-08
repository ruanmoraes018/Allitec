from filiais.forms import EmpresaLoginForm
from django.urls import reverse_lazy
from django.views import generic
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from filiais.models import Filial, Usuario
from django.shortcuts import render, redirect, get_object_or_404
from .forms import UsuarioCadastroForm
from django.contrib import messages
from django.core.paginator import Paginator
from util.permissoes import verifica_permissao
from datetime import datetime
from .permissoes import APPS_PERMISSOES, agrupar_permissoes_por_grupo
from empresas.models import Empresa
from django.db.models import Q
from django.contrib.auth.models import Permission
from django.utils.text import slugify
from util.logs import gerar_alteracoes, registrar_log
from django.db import DatabaseError, IntegrityError, transaction
from django.core.exceptions import ObjectDoesNotExist
from django.contrib.auth import update_session_auth_hash

@login_required
def checar_permissao(request):
    nome_perm = request.GET.get('perm')
    if not nome_perm:
        return JsonResponse({'erro': 'Permissão não informada'}, status=400)
    permitido = nome_perm in request.user.get_all_permissions()
    return JsonResponse({'permitido': permitido})

class Registro(generic.CreateView):
    form_class = EmpresaLoginForm
    success_url = reverse_lazy('login')
    template_name = 'registration/registro.html'

def buscar_empresa(request):
    id_empresa = request.GET.get("id_empresa")
    try:
        empresa = Empresa.objects.get(id=id_empresa, principal="Sim")
        if empresa.situacao == "Inativa": return JsonResponse({"success": False, "warning": "ID de empresa sem contrato ativo!"})
        return JsonResponse({"success": True, "fantasia": empresa.fantasia})
    except Empresa.DoesNotExist: return JsonResponse({"success": False})

@login_required
@verifica_permissao('filiais.view_usuario')
@login_required
def lista_usuarios(request):
    s = request.GET.get('s')
    tp = request.GET.get('tp')
    f_s = request.GET.get('sit')
    dt_ini = request.GET.get('dt_ini')
    dt_fim = request.GET.get('dt_fim')
    p_dt = request.GET.get('p_dt')
    reg = request.GET.get('reg', '10')
    empresa = request.user.empresa
    filial_user = request.user.filial_user
    if filial_user is None: usuarios = Usuario.objects.none()
    else:
        filial_principal = (filial_user if filial_user.principal else filial_user.vinculada_a)
        filiais_ids = (Filial.objects.filter(empresa=empresa).filter(Q(codigo=filial_principal.codigo) | Q(vinculada_a=filial_principal)).values_list('id', flat=True))
        usuarios = (Usuario.objects.filter(empresa=empresa, filial_user_id__in=filiais_ids).select_related('filial_user'))
    # BUSCA POR DESCRIÇÃO
    if tp == 'desc' and s:
        usuarios = usuarios.filter(first_name__icontains=s).order_by('first_name')
    # BUSCA POR CÓDIGO LOCAL
    elif tp == 'cod' and s:
        usuarios = usuarios.filter(codigo_local__icontains=s).order_by('codigo_local')
    else: usuarios = usuarios.order_by('codigo_local')
    # FILTRO POR DATA
    if p_dt == 'Sim' and dt_ini and dt_fim:
        try:
            dt_ini_dt = datetime.strptime(dt_ini, '%d/%m/%Y').date()
            dt_fim_dt = datetime.strptime(dt_fim, '%d/%m/%Y').date()
            usuarios = usuarios.filter(date_joined__range=(dt_ini_dt, dt_fim_dt))
        except ValueError: usuarios = Usuario.objects.none()
    # SITUAÇÃO
    if f_s and f_s.lower() != 'todos':
        if f_s.lower() == 'true': usuarios = usuarios.filter(is_active=True)
        elif f_s.lower() == 'false': usuarios = usuarios.filter(is_active=False)
    # PAGINAÇÃO
    if reg == 'todos': num_pagina = usuarios.count() or 1
    else:
        try: num_pagina = int(reg)
        except ValueError: num_pagina = 10
    paginator = Paginator(usuarios, num_pagina)
    page = request.GET.get('page')
    usuarios = paginator.get_page(page)
    return render(request, 'usuarios/lista.html', {'usuarios': usuarios, 's': s, 'tp': tp, 'dt_ini': dt_ini, 'dt_fim': dt_fim, 'p_dt': p_dt, 'reg': reg, 'f_s': f_s})

@login_required
def lista_usuarios_ajax(request):
    termo_busca = request.GET.get('term') or request.GET.get('q') or ''
    empresa = request.user.empresa
    try:
        if termo_busca.isdigit(): condicao_busca = Q(first_name__icontains=termo_busca) | Q(codigo_local=termo_busca)
        else: condicao_busca = Q(first_name__icontains=termo_busca)
        usuarios = Usuario.objects.filter(condicao_busca & Q(empresa=empresa))[:20]
        results = [{'id': p.codigo_local, 'text': f"{p.first_name.upper()}"} for p in usuarios]
        return JsonResponse({'results': results})
    except Exception as e:
        return JsonResponse({'results': [], 'error': str(e)})

@login_required
def add_usuario(request):
    error_messages = []
    # 1. Validação de Permissão de Acesso
    if not request.user.has_perm('filiais.add_usuario'):
        messages.info(request, 'Você não tem permissão para adicionar usuários.')
        return redirect('/usuarios/lista/')
    usuario_logado = request.user
    # 2. Segurança Multi-empresa: Garante que o usuário logado possui uma empresa ativa na sessão
    empresa_alvo = usuario_logado.empresa
    if not empresa_alvo:
        messages.error(request, 'Erro crítico: Seu usuário não está vinculado a nenhuma empresa cadastrada.')
        return redirect('/usuarios/lista/')
    filial = usuario_logado.filial_user
    if not filial:
        messages.error(request, 'Erro: Seu usuário precisa estar vinculado a uma filial padrão para cadastrar outros usuários.')
        return redirect('/usuarios/lista/')
    # 3. Validação do Limite de Usuários Ativos da Empresa
    qtd_permitida = empresa_alvo.qtd_usuarios
    usuarios_ativos = Usuario.objects.filter(empresa=empresa_alvo, is_active=True).exclude(codigo_local=1).count()
    if usuarios_ativos >= qtd_permitida:
        messages.warning(request, f'Limite de {qtd_permitida} usuário(s) ativos atingido para sua empresa.')
        return redirect('/usuarios/lista/')
    # 4. Preparação das Permissões para renderização na Tela
    todas_permissoes = Permission.objects.filter(content_type__app_label__in=APPS_PERMISSOES)
    permissoes_por_grupo = agrupar_permissoes_por_grupo(todas_permissoes)
    grupos_marcados = []
    if request.method != 'POST':
        form = UsuarioCadastroForm(empresa=empresa_alvo)
        return render(request, 'usuarios/add.html', {'form': form, 'error_messages': error_messages})
    form = UsuarioCadastroForm(request.POST,files=request.FILES,empresa=empresa_alvo,opfilial=request.POST.get("opfilial"),opformas=request.POST.get("opformas"),
        optabelas=request.POST.get("optabelas")
    )
    if not form.is_valid():
        permissoes_selecionadas = form.cleaned_data.get('permissoes', []) if form.cleaned_data else []
        for grupo, permissoes_lista in permissoes_por_grupo.items():
            if all(perm in permissoes_selecionadas for perm in permissoes_lista):
                grupos_marcados.append(slugify(grupo))
        for field in form:
            for error in field.errors:
                error_messages.append(f"<i class='fa-solid fa-xmark'></i> Campo ({field.label}): {error}")
        context = {'form':form,'filial':filial,'permissoes_por_grupo':permissoes_por_grupo,'grupos_marcados':grupos_marcados,'error_messages':error_messages}
        return render(request, 'usuarios/add.html', context)
    try:
        with transaction.atomic():
            novo_user = form.save()
            form.save_m2m()
            registrar_log(request, "CRIAR", "Usuário", novo_user.first_name,f"Adicionou o usuário: {novo_user.codigo_local} - {novo_user.first_name}",
                novo_user.id, gerar_alteracoes(obj_novo=novo_user)
            )
            # Vincula as permissões selecionadas no Checkbox
            messages.success(request, 'Usuário cadastrado com sucesso.')
            return redirect('/usuarios/lista/')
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
    permissoes_selecionadas = form.cleaned_data.get('permissoes', []) if form.cleaned_data else []
    for grupo, permissoes_lista in permissoes_por_grupo.items():
        if all(perm in permissoes_selecionadas for perm in permissoes_lista):
            grupos_marcados.append(slugify(grupo))
    context = {'form':form,'filial':filial,'permissoes_por_grupo':permissoes_por_grupo,'grupos_marcados':grupos_marcados,'error_messages':error_messages}
    return render(request, 'usuarios/add.html', context)

@login_required
def att_usuario(request, codigo_local):
    error_messages = []
    empresa = request.user.empresa
    usuario = get_object_or_404(Usuario, codigo_local=codigo_local, empresa=empresa)
    it_old = Usuario.objects.get(codigo_local=usuario.codigo_local, empresa=empresa)
    if not request.user.has_perm('filiais.change_usuario'):
        messages.info(request, 'Você não tem permissão para editar usuários.')
        return redirect('/usuarios/lista/')
    filial = usuario.filial_user
    todas_permissoes = Permission.objects.filter(content_type__app_label__in=APPS_PERMISSOES)
    permissoes_por_grupo = agrupar_permissoes_por_grupo(todas_permissoes)
    grupos_marcados = []
    if request.method != 'POST':
        permissao_ids = list(usuario.user_permissions.values_list('id', flat=True))
        form = UsuarioCadastroForm(instance=usuario, empresa=empresa, initial={
            'permissoes':permissao_ids,'formas_pagamento':list(usuario.formas_pagamento.values_list('codigo',flat=True)),
            'tabelas_preco':list(usuario.tabelas_preco.values_list('codigo', flat=True)),'filiais_permitidas':list(usuario.filiais_permitidas.values_list('codigo',flat=True)),
        })
        for grupo, permissoes in permissoes_por_grupo.items():
            if all(perm.id in permissao_ids for perm in permissoes): grupos_marcados.append(slugify(grupo))
        context = {'form': form, 'usuario': usuario, 'filial': filial, 'permissoes_por_grupo': permissoes_por_grupo, 'grupos_marcados': grupos_marcados,'error_messages':error_messages}
        return render(request, 'usuarios/att.html', context)
    form = UsuarioCadastroForm(
        request.POST, request.FILES, instance=usuario,      # ou sem instance no cadastro
        empresa=empresa, opfilial=request.POST.get("opfilial"), opformas=request.POST.get("opformas"), optabelas=request.POST.get("optabelas"))
    if not form.is_valid():
        permissoes_selecionadas = form.cleaned_data.get('permissoes', [])
        for grupo, permissoes in permissoes_por_grupo.items():
            if all(perm in permissoes_selecionadas for perm in permissoes):
                grupos_marcados.append(slugify(grupo))
        for field in form:
            for error in field.errors:
                error_messages.append(f"<i class='fa-solid fa-xmark'></i> Campo ({field.label}): {error}")
        return render(request, 'usuarios/att.html', {'form': form, 'error_messages': error_messages})
    try:
        with transaction.atomic():
            user = form.save()
            form.save_m2m()
            # Mantém a sessão ativa caso o próprio usuário tenha alterado a senha
            if user.pk == request.user.pk:
                update_session_auth_hash(request, user)
            registrar_log(request,"ALTERAR","Usuário",user.first_name,f"Alterou o usuário: {user.codigo_local} - {user.first_name}",user.id,gerar_alteracoes(it_old, user))
            next_url = request.POST.get('next') or request.GET.get('next')
            messages.success(request, 'Usuário atualizado com sucesso.')
            if next_url:
                return redirect(next_url)
            return redirect(f'/usuarios/lista/?tp=cod&s={usuario.codigo_local}')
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
    permissao_ids = list(usuario.user_permissions.values_list('id', flat=True))
    for grupo, permissoes in permissoes_por_grupo.items():
        if all(perm.id in permissao_ids for perm in permissoes): grupos_marcados.append(slugify(grupo))
    context = {'form': form, 'usuario': usuario, 'filial': filial, 'permissoes_por_grupo': permissoes_por_grupo, 'grupos_marcados': grupos_marcados,'error_messages':error_messages}
    return render(request, 'usuarios/att.html', context)

@login_required
def del_usuario(request, codigo_local):
    usuario = get_object_or_404(Usuario, codigo_local=codigo_local, empresa=request.user.empresa)
    if not request.user.has_perm('filiais.delete_usuario'):
        messages.info(request, 'Você não tem permissão para deletar usuários.')
        return redirect('/usuarios/lista/')
    if usuario.username.lower() == 'allitec':
        messages.error(request, 'Você não tem permissão para deletar este usuário.')
        return redirect('/usuarios/lista/')
    else:
        try:
            with transaction.atomic():
                registrar_log(request,"EXCLUIR","Usuário",usuario.first_name,f"Excluiu o Usuário: {usuario.codigo_local} - {usuario.first_name}",usuario.id,
                    gerar_alteracoes(obj_antigo=usuario)
                )
                usuario.delete()
                messages.success(request, 'Usuário excluído com sucesso.')
                return redirect('/usuarios/lista/')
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
        return redirect('/usuarios/lista/')