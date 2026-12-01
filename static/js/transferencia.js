$(function () {
    'use strict';
    const CFG = window.TRANSF_CFG;
    const itens = [];          // {codigo, descricao, unid, marca, saldo, quantidade}
    let prodAtual = null;      // produto carregado nos campos de entrada
    let buscando = false;
    let buscaPag = 1;

    // ---------- utilidades ----------
    const esc = (s) => $('<div>').text(s ?? '').html();
    const parseNum = (v) => {
        const n = parseFloat(String(v ?? '').trim().replace(/\./g, '').replace(',', '.'));
        return isNaN(n) ? 0 : n;
    };
    const fmtQtd = (n) => Number(n).toLocaleString('pt-BR', { minimumFractionDigits: 3, maximumFractionDigits: 3 });
    const r3 = (n) => Math.round(Number(n) * 1000);          // compara decimais sem erro de ponto flutuante
    const estoqueOrigem = () => $('#id_estoque_origem').val();
    const camposProd = '#id_desc_prodT,#id_marcaProdT,#id_unidProdutoT,#id_grupoProdT,#id_saldoProdT';

    // ---------- estoque padrão ao escolher a filial ----------
    function carregarEstoquePadrao(filialSel, estoqueSel) {
        $(filialSel).on('change', function () {
            const cod = $(this).val();
            if (!cod) { $(estoqueSel).val('').trigger('change'); return; }
            $.get(CFG.urlEstoquePadrao.replace('__COD__', cod))
                .done((r) => $(estoqueSel).val(r.codigo ? String(r.codigo) : '').trigger('change'))
                .fail(() => toast('Não foi possível carregar o estoque padrão da filial.', 'warning'));
        });
    }
    carregarEstoquePadrao('#id_filial_origem', '#id_estoque_origem');
    carregarEstoquePadrao('#id_filial_destino', '#id_estoque_destino');

    // Trocou o estoque de origem: o produto em edição e os saldos da lista ficam desatualizados
    $('#id_estoque_origem').on('change', function () {
        limparProduto();
        $('#id_cod_produtoT').val('');
        atualizarSaldos();
    });

    // ---------- produto atual (campos de entrada) ----------
    function limparProduto() {
        prodAtual = null;
        $(camposProd).val('');
    }

    function preencherProduto(p) {
        prodAtual = {
            codigo: p.id, descricao: p.desc_prod || '', marca: p.marca || '',
            unid: p.unidProd || '', saldo: Number(p.estoque_prod) || 0,
        };
        $('#id_cod_produtoT').val(p.id);
        $('#id_desc_prodT').val(prodAtual.descricao);
        $('#id_marcaProdT').val(prodAtual.marca);
        $('#id_unidProdutoT').val(prodAtual.unid);
        $('#id_grupoProdT').val(p.grupo || '');
        $('#id_saldoProdT').val(fmtQtd(prodAtual.saldo));
        $('#id_quantidadeT').val('1,000').trigger('focus').select();
    }

    // ---------- busca por código (mesmo padrão do buscarProduto) ----------
    function buscarPorCodigo(elemento) {
        const cod = $(elemento).val().trim();
        if (cod === '') { limparProduto(); return; }
        if (prodAtual && String(prodAtual.codigo) === cod) return;   // evita buscar de novo no blur após o Enter
        if (buscando) return;
        if (!estoqueOrigem()) { toast('Defina o estoque de origem antes de buscar produtos.', 'warning'); return; }
        buscando = true;
        iniciarLoading();
        $.ajax({
            url: CFG.urlBusca, method: 'GET',
            data: { s: cod, tp: 'cod', estoque: estoqueOrigem(), inc_preco: 0 },
            success: function (response) {
                const lista = response.produtos || [];
                const p = lista.find((x) => String(x.id) === cod) || lista[0];   // prefere o código exato
                fecharLoading();
                if (p) { preencherProduto(p); }
                else { toast('Código de produto não encontrado!', 'warning'); limparProduto(); }
            },
            error: function () { limparProduto(); erroInternet(); },
            complete: function () { buscando = false; },
        });
    }
    $('#id_cod_produtoT').on('blur', function () { buscarPorCodigo(this); });
    $('#id_cod_produtoT').on('keydown', function (e) {
        if (e.key === 'Enter') { e.preventDefault(); buscarPorCodigo(this); }
    });
    $('#id_cod_produtoT').on('input', function () {
        if (prodAtual && String(prodAtual.codigo) !== $(this).val().trim()) limparProduto();
    });

    // ---------- busca por descrição (modal) ----------
    function buscarPorDescricao(page) {
        const termo = $('#busca-desc-termo').val().trim();
        if (termo.length < 2) { toast('Digite ao menos 2 caracteres.', 'warning'); return; }
        buscaPag = page || 1;
        $.ajax({
            url: CFG.urlBusca, method: 'GET',
            data: { s: termo, tp: 'desc', estoque: estoqueOrigem(), inc_preco: 0, num_pag: 10, page: buscaPag },
            success: renderResultados,
            error: erroInternet,
        });
    }

    function renderResultados(r) {
        const $tb = $('#tb-busca-prod').empty();
        const lista = r.produtos || [];
        if (!lista.length) {
            $tb.append('<tr><td colspan="5" class="text-center text-muted py-3">Nenhum produto encontrado.</td></tr>');
        }
        lista.forEach((p) => {
            $('<tr style="cursor:pointer">').data('prod', p).html(`
                <td class="text-center fw-bold text-secondary">#${esc(p.id)}</td>
                <td>${esc(p.desc_prod)}</td>
                <td>${esc(p.marca)}</td>
                <td class="text-center">${esc(p.unidProd)}</td>
                <td class="text-end">${fmtQtd(p.estoque_prod)}</td>`).appendTo($tb);
        });
        $('#busca-pag-info').text(`Página ${r.page} de ${r.num_pages}`);
        $('#busca-prev').prop('disabled', !r.has_prev);
        $('#busca-next').prop('disabled', !r.has_next);
    }

    const modalBusca = () => bootstrap.Modal.getOrCreateInstance(document.getElementById('modalBuscaProd'));
    $('#btn-busca-desc').on('click', function () {
        if (!estoqueOrigem()) { toast('Defina o estoque de origem antes de buscar produtos.', 'warning'); return; }
        modalBusca().show();
    });
    $('#modalBuscaProd').on('shown.bs.modal', () => $('#busca-desc-termo').trigger('focus').select());
    $('#btn-busca-desc-go').on('click', () => buscarPorDescricao(1));
    $('#busca-desc-termo').on('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); buscarPorDescricao(1); } });
    $('#busca-prev').on('click', () => buscarPorDescricao(buscaPag - 1));
    $('#busca-next').on('click', () => buscarPorDescricao(buscaPag + 1));
    $('#tb-busca-prod').on('click', 'tr', function () {
        const p = $(this).data('prod');
        if (!p) return;
        preencherProduto(p);
        modalBusca().hide();
    });

    // ---------- lista de itens ----------
    function adicionarItem() {
        if (!prodAtual) { toast('Informe um produto válido.', 'warning'); $('#id_cod_produtoT').trigger('focus'); return; }
        const qtd = parseNum($('#id_quantidadeT').val());
        if (qtd <= 0) { toast('Informe uma quantidade maior que zero.', 'warning'); $('#id_quantidadeT').trigger('focus').select(); return; }

        const existente = itens.find((i) => String(i.codigo) === String(prodAtual.codigo));
        const total = (existente ? existente.quantidade : 0) + qtd;
        if (r3(total) > r3(prodAtual.saldo)) {
            toast(`Saldo insuficiente. Disponível: ${fmtQtd(prodAtual.saldo)}`, 'warning');
            return;
        }
        if (existente) { existente.quantidade = total; existente.saldo = prodAtual.saldo; }
        else { itens.push({ ...prodAtual, quantidade: qtd }); }

        limparProduto();
        $('#id_cod_produtoT, #id_quantidadeT').val('');
        render();
        $('#id_cod_produtoT').trigger('focus');
    }
    $('#btn-add-item').on('click', adicionarItem);
    $('#id_quantidadeT').on('keydown', function (e) { if (e.key === 'Enter') { e.preventDefault(); adicionarItem(); } });

    $('#tb-itens').on('click', '.btn-remover', function () {
        itens.splice($(this).closest('tr').data('idx'), 1);
        render();
    });
    $('#tb-itens').on('change', '.input-qtd', function () {
        const item = itens[$(this).closest('tr').data('idx')];
        const qtd = parseNum($(this).val());
        if (qtd <= 0) toast('Quantidade deve ser maior que zero.', 'warning');
        else if (typeof item.saldo === 'number' && r3(qtd) > r3(item.saldo)) toast(`Saldo insuficiente. Disponível: ${fmtQtd(item.saldo)}`, 'warning');
        else item.quantidade = qtd;
        render();
    });

    function render() {
        const $tb = $('#tb-itens').empty();
        let totalQtd = 0;
        itens.forEach((i, idx) => {
            totalQtd += i.quantidade;
            $tb.append(`
                <tr data-idx="${idx}">
                    <td class="text-center fw-bold text-secondary">#${esc(i.codigo)}</td>
                    <td>${esc(i.descricao)}</td>
                    <td class="text-center">${esc(i.unid)}</td>
                    <td>${esc(i.marca)}</td>
                    <td class="text-end">${typeof i.saldo === 'number' ? fmtQtd(i.saldo) : '-'}</td>
                    <td><input type="text" class="form-control form-control-sm border-dark-subtle text-end input-qtd" inputmode="decimal" value="${fmtQtd(i.quantidade)}"></td>
                    <td class="text-center"><button type="button" class="btn btn-light btn-sm border btn-remover"><i class="fas fa-trash text-danger"></i></button></td>
                </tr>`);
        });
        $('#sem-itens').toggle(itens.length === 0);
        $('#tot-itens').text(itens.length);
        $('#tot-qtd').text(fmtQtd(totalQtd));
        $('#itens_json').val(JSON.stringify(itens.map((i) => ({ codigo: i.codigo, quantidade: i.quantidade.toFixed(3) }))));
    }

    // Atualiza os saldos de todos os itens para o estoque de origem atual
    function atualizarSaldos() {
        if (!itens.length) return;
        const est = estoqueOrigem();
        if (!est) { itens.forEach((i) => { i.saldo = null; }); render(); return; }
        const reqs = itens.map((i) =>
            $.get(CFG.urlSaldo, { estoque: est, produto: i.codigo }).done((r) => { i.saldo = parseFloat(r.saldo); })
        );
        $.when.apply($, reqs).always(render);
    }

    // ---------- reidratar (edição ou POST com erro) ----------
    (function reidratar() {
        let salvos = [];
        try { salvos = JSON.parse($('#itens_json').val() || '[]'); } catch (e) { salvos = []; }
        salvos.forEach((s) => itens.push({
            codigo: s.codigo, descricao: s.descricao || `Produto ${s.codigo}`,
            unid: s.unid || '', marca: s.marca || '', saldo: null,
            quantidade: parseFloat(s.quantidade) || 0,
        }));
        render();
        atualizarSaldos();
    })();

    // ---------- confirmação / envio ----------
    function abrirConfirmacao(efetivar) {
        if (!$('#id_filial_origem').val() || !$('#id_filial_destino').val()) {
            toast('Informe a filial de origem e a de destino.', 'warning'); return;
        }
        const eo = estoqueOrigem(), ed = $('#id_estoque_destino').val();
        if (eo && ed && eo === ed) { toast('O estoque de origem e o de destino devem ser diferentes.', 'warning'); return; }
        if (!itens.length) { toast('Adicione ao menos um item.', 'warning'); return; }

        $('#efetivar').val(efetivar ? '1' : '0');
        $('#msg-confirmacao').text(efetivar
            ? 'Você confirma a INCLUSÃO E APROVAÇÃO DA TRANSFERÊNCIA? O estoque será movimentado imediatamente.'
            : 'Você confirma a INCLUSÃO DA TRANSFERÊNCIA (ficará como rascunho)?');
        bootstrap.Modal.getOrCreateInstance(document.getElementById('staticBackdrop')).show();
    }
    $('#btnCriarTransf').on('click', () => abrirConfirmacao(false));
    $('#btnCriarAprovarTransf').on('click', () => abrirConfirmacao(true));
});