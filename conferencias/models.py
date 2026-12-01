from decimal import Decimal
from django.db import models, transaction
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.utils import timezone

class ConferenciaEstoque(models.Model):
    GERAL = 'GERAL'
    PARCIAL = 'PARCIAL'
    TIPO_CHOICES = [(GERAL, 'Inventário geral'),(PARCIAL, 'Inventário parcial'),]
    ABERTA = 'ABERTA'
    EM_ANDAMENTO = 'EM_ANDAMENTO'
    AGUARDANDO = 'AGUARDANDO'
    APROVADA = 'APROVADA'
    FINALIZADA = 'FINALIZADA'
    CANCELADA = 'CANCELADA'
    SITUACAO_CHOICES = [(ABERTA, 'Aberta'),(EM_ANDAMENTO, 'Em andamento'),(AGUARDANDO, 'Aguardando aprovação'),
        (APROVADA, 'Aprovada'),(FINALIZADA, 'Finalizada'),(CANCELADA, 'Cancelada'),
    ]
    codigo = models.PositiveIntegerField(verbose_name='Código',blank=True,null=True)
    empresa = models.ForeignKey('empresas.Empresa',on_delete=models.PROTECT,related_name='conferencias_estoque')
    estoque = models.ForeignKey('estoques.Estoque',on_delete=models.PROTECT,related_name='conferencias',verbose_name='Estoque')
    tipo = models.CharField(max_length=20,choices=TIPO_CHOICES,default=GERAL,verbose_name='Tipo de conferência')
    situacao = models.CharField(max_length=20,choices=SITUACAO_CHOICES,default=ABERTA,verbose_name='Situação')
    responsavel = models.ForeignKey('filiais.Usuario',on_delete=models.PROTECT,related_name='conferencias_abertas',verbose_name='Responsável')
    aprovado_por = models.ForeignKey('filiais.Usuario',on_delete=models.SET_NULL,null=True,blank=True,related_name='conferencias_aprovadas',verbose_name='Aprovado por')
    data_abertura = models.DateTimeField(default=timezone.now,verbose_name='Data de abertura')
    data_finalizacao = models.DateTimeField(null=True,blank=True,verbose_name='Data de finalização')
    data_aprovacao = models.DateTimeField(null=True,blank=True,verbose_name='Data de aprovação')
    data_encerramento = models.DateTimeField(null=True,blank=True,verbose_name='Data de encerramento')
    observacao = models.TextField(blank=True,null=True,verbose_name='Observações')
    data_atualizacao = models.DateTimeField(auto_now=True)
    data_inicio_contagem = models.DateTimeField(null=True,blank=True,verbose_name='Data de início da contagem')

    class Meta:
        verbose_name = 'Conferência de estoque'
        verbose_name_plural = 'Conferências de estoque'
        ordering = ['-data_abertura']
        constraints = [models.UniqueConstraint(fields=['empresa', 'codigo'],name='unique_codigo_conferencia_empresa')]
        indexes = [models.Index(fields=['empresa', 'situacao']),models.Index(fields=['estoque', 'situacao']),models.Index(fields=['data_abertura']),]
        permissions = [
            ('relatorio_inventario_valorizado', 'Pode visualizar relatório de inventário valorizado'),
        ]

    def save(self, *args, **kwargs):
        if self.estoque_id:
            estoque = self.estoque
            if self.empresa_id and self.empresa_id != estoque.empresa_id:
                raise ValidationError('O estoque pertence a outra empresa.')
            self.empresa_id = estoque.empresa_id
        if self._state.adding and not self.codigo:
            if not self.empresa_id:
                raise ValidationError('A empresa precisa ser informada.')
            with transaction.atomic():
                from empresas.models import Empresa
                Empresa.objects.select_for_update().get(pk=self.empresa_id)
                ultimo = (ConferenciaEstoque.objects.filter(empresa_id=self.empresa_id).aggregate(max_codigo=models.Max('codigo')).get('max_codigo') or 0)
                self.codigo = ultimo + 1
                super().save(*args, **kwargs)
            return
        super().save(*args, **kwargs)

    def __str__(self):
        return f'Conferência #{self.codigo} - {self.estoque}'

class ItemConferencia(models.Model):
    # Status da contagem
    NAO_CONTADO = 'NAO_CONTADO'
    CONTADO = 'CONTADO'
    NAO_LOCALIZADO = 'NAO_LOCALIZADO'
    STATUS_CONTAGEM_CHOICES = [(NAO_CONTADO, 'Não contado'),(CONTADO, 'Contado'),(NAO_LOCALIZADO, 'Não localizado'),]
    # Motivos para produto não localizado
    PROCURADO_NAO_ENCONTRADO = 'PROCURADO_NAO_ENCONTRADO'
    OUTRO_LOCAL = 'OUTRO_LOCAL'
    OUTRA_FILIAL = 'OUTRA_FILIAL'
    ERRO_CADASTRO = 'ERRO_CADASTRO'
    OUTRO_MOTIVO = 'OUTRO_MOTIVO'
    MOTIVO_NAO_LOCALIZADO_CHOICES = [
        (PROCURADO_NAO_ENCONTRADO, 'Procurado, mas não encontrado'),(OUTRO_LOCAL, 'Possivelmente armazenado em outro local'),
        (OUTRA_FILIAL, 'Possivelmente está em outra filial'),(ERRO_CADASTRO, 'Possível erro no cadastro'),(OUTRO_MOTIVO, 'Outro motivo'),
    ]
    conferencia = models.ForeignKey(ConferenciaEstoque,on_delete=models.CASCADE,related_name='itens')
    produto = models.ForeignKey('produtos.Produto',on_delete=models.PROTECT,related_name='itens_conferencia')
    saldo_abertura = models.DecimalField(max_digits=15,decimal_places=3,default=Decimal('0.000'),verbose_name='Saldo na abertura')
    saldo_sistema_contagem = models.DecimalField(max_digits=15,decimal_places=3,default=Decimal('0.000'),verbose_name='Saldo esperado na contagem')
    quantidade_contada = models.DecimalField(max_digits=15,decimal_places=3,default=Decimal('0.000'),validators=[MinValueValidator(Decimal('0.000'))],verbose_name='Quantidade física')
    status_contagem = models.CharField(max_length=20,choices=STATUS_CONTAGEM_CHOICES,default=NAO_CONTADO,verbose_name='Status da contagem')
    # Informações de produto não localizado
    motivo_nao_localizado = models.CharField(max_length=30,choices=MOTIVO_NAO_LOCALIZADO_CHOICES,blank=True,default='',verbose_name='Motivo de não localização')
    observacao_nao_localizado = models.TextField(blank=True,default='',verbose_name='Observação de não localização')
    total_leituras = models.PositiveIntegerField(default=0, verbose_name='Total de leituras')
    usuario_contagem = models.ForeignKey('filiais.Usuario',on_delete=models.SET_NULL,null=True,blank=True,related_name='itens_contados')
    data_contagem = models.DateTimeField(null=True,blank=True,verbose_name='Data da contagem')
    data_atualizacao = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Item da conferência'
        verbose_name_plural = 'Itens da conferência'
        constraints = [models.UniqueConstraint(fields=['conferencia', 'produto'],name='unique_produto_conferencia')]
        indexes = [models.Index(fields=['conferencia', 'status_contagem']),models.Index(fields=['produto']),]
    
    @property
    def diferenca(self):
        return self.quantidade_contada - self.saldo_sistema_contagem

    @property
    def possui_divergencia(self):
        return self.diferenca != Decimal('0.000')

    def clean(self):
        if self.conferencia_id and self.produto_id:
            if self.conferencia.empresa_id != self.produto.empresa_id:
                raise ValidationError('O produto pertence a outra empresa.')

    def __str__(self):
        return f'{self.produto} - {self.conferencia}'

class LeituraConferencia(models.Model):
    item = models.ForeignKey(ItemConferencia,on_delete=models.PROTECT,related_name='leituras')
    codigo_lido = models.CharField(max_length=50,verbose_name='Código lido')
    quantidade = models.DecimalField(max_digits=15,decimal_places=3,default=Decimal('1.000'),validators=[MinValueValidator(Decimal('0.001'))],verbose_name='Quantidade adicionada')
    usuario = models.ForeignKey('filiais.Usuario',on_delete=models.PROTECT,related_name='leituras_conferencia')
    data_leitura = models.DateTimeField(default=timezone.now,verbose_name='Data da leitura')

    class Meta:
        verbose_name = 'Leitura da conferência'
        verbose_name_plural = 'Leituras da conferência'
        ordering = ['-data_leitura']
        indexes = [models.Index(fields=['item', 'data_leitura']),models.Index(fields=['codigo_lido']),]

    def __str__(self):
        return f'{self.codigo_lido} - {self.item.produto}'

class AjusteConferencia(models.Model):
    item = models.ForeignKey(ItemConferencia,on_delete=models.PROTECT,related_name='ajustes')
    quantidade_anterior = models.DecimalField(max_digits=15,decimal_places=3,verbose_name='Quantidade anterior')
    quantidade_nova = models.DecimalField(max_digits=15,decimal_places=3,verbose_name='Nova quantidade')
    motivo = models.TextField(verbose_name='Motivo da alteração')
    usuario = models.ForeignKey('filiais.Usuario',on_delete=models.PROTECT,related_name='ajustes_conferencia')
    data_hora = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = 'Ajuste de contagem'
        verbose_name_plural = 'Ajustes de contagem'
        ordering = ['-data_hora']
        indexes = [models.Index(fields=['item', 'data_hora']),]

    def __str__(self):
        return f'Ajuste - {self.item.produto}'