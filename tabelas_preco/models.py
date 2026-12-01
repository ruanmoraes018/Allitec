from django.db import models
from django.db import transaction

class TabelaPreco(models.Model):
    codigo = models.PositiveIntegerField(blank=True, null=True)
    descricao = models.CharField(max_length=100)
    margem = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    tipo = models.CharField(max_length=8, choices=[('A vista', 'A vista'), ('A prazo', 'A prazo')], default='A vista', verbose_name="Tipo de Plano")
    empresa = models.ForeignKey('empresas.Empresa', on_delete=models.CASCADE)
    def save(self, *args, **kwargs):
        self.descricao = self.descricao.strip().upper()
        if self._state.adding and self.empresa_id and not self.codigo:
            with transaction.atomic():
                ult = (TabelaPreco.objects.select_for_update().filter(empresa_id=self.empresa_id).aggregate(max_codigo=models.Max('codigo'))['max_codigo'] or 0)
                self.codigo = ult + 1
                super().save(*args, **kwargs)
            return
        super().save(*args, **kwargs)

    def __str__(self):
        return self.descricao

    class Meta:
        verbose_name_plural = "Tabelas de Preço"
        constraints = [
            models.UniqueConstraint(fields=['descricao', 'empresa'], name='unique_descricao_por_empresa'),
            models.UniqueConstraint(fields=['codigo', 'empresa'], name='unique_codigo_tabela_empresa')
        ]