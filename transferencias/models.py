# estoques/models.py
from decimal import Decimal
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models, transaction
from django.db.models import Max
from django.utils import timezone

class TransferenciaEstoque(models.Model):
    PENDENTE = 'PENDENTE'
    CONCLUIDA = 'CONCLUIDA'
    CANCELADA = 'CANCELADA'
    STATUS_CHOICES = [(PENDENTE, 'Pendente'),(CONCLUIDA, 'Concluída'),(CANCELADA, 'Cancelada'),]
    empresa = models.ForeignKey('empresas.Empresa', on_delete=models.CASCADE,related_name='transferencias_estoque', verbose_name='Empresa',)
    codigo = models.PositiveIntegerField(editable=False, verbose_name='Número')
    filial_origem = models.ForeignKey('filiais.Filial', on_delete=models.PROTECT,related_name='transferencias_saida', verbose_name='Filial de origem',)
    estoque_origem = models.ForeignKey('estoques.Estoque', on_delete=models.PROTECT,related_name='transferencias_saida', verbose_name='Estoque de origem',blank=True)
    filial_destino = models.ForeignKey('filiais.Filial', on_delete=models.PROTECT,related_name='transferencias_entrada', verbose_name='Filial de destino',)
    estoque_destino = models.ForeignKey('estoques.Estoque', on_delete=models.PROTECT,related_name='transferencias_entrada', verbose_name='Estoque de destino',blank=True,)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=PENDENTE,verbose_name='Status', db_index=True,)
    observacao = models.CharField(max_length=255, blank=True, null=True, verbose_name='Observação')
    usuario_criacao = models.ForeignKey('filiais.Usuario', on_delete=models.SET_NULL, null=True, blank=True,related_name='transferencias_criadas', verbose_name='Criado por',)
    data_criacao = models.DateTimeField(auto_now_add=True, verbose_name='Data de criação')
    usuario_efetivacao = models.ForeignKey('filiais.Usuario', on_delete=models.SET_NULL, null=True, blank=True,related_name='transferencias_efetivadas', verbose_name='Efetivado por',)
    data_efetivacao = models.DateTimeField(null=True, blank=True, verbose_name='Data de efetivação')

    class Meta:
        verbose_name = 'Transferência de estoque'
        verbose_name_plural = 'Transferências de estoque'
        constraints = [
            models.UniqueConstraint(fields=['empresa', 'codigo'], name='uniq_transf_empresa_codigo'),
            models.CheckConstraint(check=~models.Q(estoque_origem=models.F('estoque_destino')),name='transf_estoques_diferentes',),
        ]
        permissions = [
            ('aprovar_transferencia', 'Aprovar Transferências de Estoque'),
            ('cancelar_transferencia', 'Cancelar Transferências de Estoque'),
        ]
    def __str__(self):
        return f'Transferência #{self.codigo} - {self.filial_origem} → {self.filial_destino}'

    # ---------- helpers ----------
    @staticmethod
    def _estoque_padrao(filial):
        """Retorna o estoque padrão da filial (filial.estoque.estoque_padrao)."""
        config = getattr(filial, 'estoque', None)
        return getattr(config, 'estoque_padrao', None)

    def _preencher_estoques_padrao(self):
        if self.filial_origem_id and not self.estoque_origem_id:
            self.estoque_origem = self._estoque_padrao(self.filial_origem)
        if self.filial_destino_id and not self.estoque_destino_id:
            self.estoque_destino = self._estoque_padrao(self.filial_destino)

    # ---------- validação ----------
    def clean(self):
        super().clean()
        self._preencher_estoques_padrao()
        erros = {}
        if self.filial_origem_id and not self.estoque_origem_id:
            erros['estoque_origem'] = 'A filial de origem não possui estoque padrão definido.'
        if self.filial_destino_id and not self.estoque_destino_id:
            erros['estoque_destino'] = 'A filial de destino não possui estoque padrão definido.'
        if erros:
            raise ValidationError(erros)
        if self.estoque_origem_id == self.estoque_destino_id:
            raise ValidationError('O estoque de origem e o de destino devem ser diferentes.')
        # Estoque precisa pertencer à filial escolhida (ajuste se o campo tiver outro nome)
        if self.estoque_origem.filial_id != self.filial_origem_id:
            raise ValidationError({'estoque_origem': 'Este estoque não pertence à filial de origem.'})
        if self.estoque_destino.filial_id != self.filial_destino_id:
            raise ValidationError({'estoque_destino': 'Este estoque não pertence à filial de destino.'})
        # Multiempresa: as duas filiais devem ser da mesma empresa da transferência
        if (self.filial_origem.empresa_id != self.empresa_id or self.filial_destino.empresa_id != self.empresa_id):
            raise ValidationError('As filiais devem pertencer à empresa da transferência.')

    def save(self, *args, **kwargs):
        self._preencher_estoques_padrao()
        if not self.codigo:
            with transaction.atomic():
                ultimo = (TransferenciaEstoque.objects.select_for_update().filter(empresa_id=self.empresa_id).aggregate(m=Max('codigo'))['m'] or 0)
                self.codigo = ultimo + 1
                return super().save(*args, **kwargs)
        return super().save(*args, **kwargs)

    # ---------- ações ----------
    @transaction.atomic
    def efetivar(self, usuario=None):
        """Baixa na origem, entrada no destino e gera os movimentos."""
        from produtos.models import SaldoEstoque, MovimentoEstoque
        transf = TransferenciaEstoque.objects.select_for_update().get(pk=self.pk)
        if transf.status != self.PENDENTE:
            raise ValidationError('Apenas transferências pendentes podem ser efetivadas.')
        itens = list(transf.itens.select_related('produto'))
        if not itens:
            raise ValidationError('A transferência não possui itens.')
        # Ordem fixa de lock (produto, estoque) para evitar deadlock entre transferências cruzadas
        ids_estoques = sorted([transf.estoque_origem_id, transf.estoque_destino_id])
        for item in sorted(itens, key=lambda i: i.produto_id):
            saldos = {}
            for est_id in ids_estoques:
                saldo, _ = SaldoEstoque.objects.select_for_update().get_or_create(estoque_id=est_id, produto_id=item.produto_id,)
                saldos[est_id] = saldo
            origem = saldos[transf.estoque_origem_id]
            destino = saldos[transf.estoque_destino_id]
            if origem.quantidade < item.quantidade:
                raise ValidationError(f'Saldo insuficiente para "{item.produto.desc_prod}": disponível {origem.quantidade}, solicitado {item.quantidade}.')
            ant_origem, ant_destino = origem.quantidade, destino.quantidade
            origem.quantidade = ant_origem - item.quantidade
            destino.quantidade = ant_destino + item.quantidade
            origem.save(update_fields=['quantidade', 'data_atualizacao'])
            destino.save(update_fields=['quantidade', 'data_atualizacao'])
            desc = f'Transferência #{transf.codigo}'
            MovimentoEstoque.objects.create(estoque_id=transf.estoque_origem_id, produto_id=item.produto_id,quantidade=item.quantidade, tipo=MovimentoEstoque.TRANSFERENCIA,
                saldo_anterior=ant_origem, saldo_posterior=origem.quantidade,descricao=f'{desc} (saída para {transf.filial_destino})'[:255],usuario=usuario,
            )
            MovimentoEstoque.objects.create(estoque_id=transf.estoque_destino_id, produto_id=item.produto_id,quantidade=item.quantidade, tipo=MovimentoEstoque.TRANSFERENCIA,
                saldo_anterior=ant_destino, saldo_posterior=destino.quantidade,descricao=f'{desc} (entrada de {transf.filial_origem})'[:255],usuario=usuario,
            )
        transf.status = self.CONCLUIDA
        transf.usuario_efetivacao = usuario
        transf.data_efetivacao = timezone.now()
        transf.save(update_fields=['status', 'usuario_efetivacao', 'data_efetivacao'])
        self.status = transf.status
        self.usuario_efetivacao = usuario
        self.data_efetivacao = transf.data_efetivacao

    @transaction.atomic
    def cancelar(self, usuario=None):
        """Cancela uma transferência concluída e estorna o estoque (inverso do efetivar)."""
        from produtos.models import SaldoEstoque, MovimentoEstoque

        transf = TransferenciaEstoque.objects.select_for_update().get(pk=self.pk)
        if transf.status != self.CONCLUIDA:
            raise ValidationError('Apenas transferências concluídas podem ser canceladas.')

        itens = list(transf.itens.select_related('produto'))
        ids_estoques = sorted([transf.estoque_origem_id, transf.estoque_destino_id])  # mesma ordem de lock do efetivar

        for item in sorted(itens, key=lambda i: i.produto_id):
            saldos = {}
            for est_id in ids_estoques:
                saldo, _ = SaldoEstoque.objects.select_for_update().get_or_create(
                    estoque_id=est_id, produto_id=item.produto_id,
                )
                saldos[est_id] = saldo

            origem = saldos[transf.estoque_origem_id]    # recebe de volta
            destino = saldos[transf.estoque_destino_id]  # devolve

            # A mercadoria pode já ter sido vendida/movimentada no destino
            if destino.quantidade < item.quantidade:
                raise ValidationError(
                    f'Não é possível cancelar: o estoque de destino ({transf.filial_destino}) não tem saldo '
                    f'suficiente para estornar "{item.produto.desc_prod}" '
                    f'(disponível {destino.quantidade}, a estornar {item.quantidade}). '
                    f'Faça uma transferência inversa.'
                )

            ant_origem, ant_destino = origem.quantidade, destino.quantidade
            origem.quantidade = ant_origem + item.quantidade
            destino.quantidade = ant_destino - item.quantidade
            origem.save(update_fields=['quantidade', 'data_atualizacao'])
            destino.save(update_fields=['quantidade', 'data_atualizacao'])

            desc = f'Estorno da transferência #{transf.codigo} (cancelamento)'
            MovimentoEstoque.objects.create(
                estoque_id=transf.estoque_destino_id, produto_id=item.produto_id,
                quantidade=item.quantidade, tipo=MovimentoEstoque.TRANSFERENCIA,
                saldo_anterior=ant_destino, saldo_posterior=destino.quantidade,
                descricao=f'{desc} - saída para {transf.filial_origem}'[:255], usuario=usuario,
            )
            MovimentoEstoque.objects.create(
                estoque_id=transf.estoque_origem_id, produto_id=item.produto_id,
                quantidade=item.quantidade, tipo=MovimentoEstoque.TRANSFERENCIA,
                saldo_anterior=ant_origem, saldo_posterior=origem.quantidade,
                descricao=f'{desc} - entrada de {transf.filial_destino}'[:255], usuario=usuario,
            )

        transf.status = self.CANCELADA
        transf.save(update_fields=['status'])
        self.status = transf.status

class ItemTransferencia(models.Model):
    transferencia = models.ForeignKey(TransferenciaEstoque, on_delete=models.CASCADE,related_name='itens', verbose_name='Transferência',)
    produto = models.ForeignKey('produtos.Produto', on_delete=models.PROTECT,related_name='itens_transferencia', verbose_name='Produto',)
    quantidade = models.DecimalField(max_digits=15, decimal_places=3,validators=[MinValueValidator(Decimal('0.001'))],verbose_name='Quantidade',)

    class Meta:
        verbose_name = 'Item da transferência'
        verbose_name_plural = 'Itens da transferência'
        constraints = [models.UniqueConstraint(fields=['transferencia', 'produto'], name='uniq_item_transf_produto'),]

    def __str__(self):
        return f'{self.produto} x {self.quantidade}'

    def clean(self):
        super().clean()
        if self.produto_id and self.transferencia_id:
            if self.produto.empresa_id != self.transferencia.empresa_id:
                raise ValidationError({'produto': 'O produto não pertence à empresa da transferência.'})