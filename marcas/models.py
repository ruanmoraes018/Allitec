from django.db import models
from django.db import transaction

# Create your models here.
class Marca(models.Model):
    codigo = models.PositiveIntegerField(blank=True, null=True)
    nome_marca = models.CharField(max_length=100)
    empresa = models.ForeignKey('empresas.Empresa', on_delete=models.CASCADE)
    def save(self, *args, **kwargs):
        self.nome_marca = self.nome_marca.strip().upper()
        if self._state.adding and self.empresa_id and not self.codigo:
            with transaction.atomic():
                ult = (Marca.objects.select_for_update().filter(empresa_id=self.empresa_id).aggregate(max_codigo=models.Max('codigo'))['max_codigo'] or 0)
                self.codigo = ult + 1
                super().save(*args, **kwargs)
            return
        super().save(*args, **kwargs)

    def __str__(self):
        return self.nome_marca

    class Meta:
        verbose_name_plural = "Marcas"
        constraints = [
            models.UniqueConstraint(fields=['nome_marca', 'empresa'], name='unique_nome_marca_por_empresa'),
            models.UniqueConstraint(fields=['codigo', 'empresa'], name='unique_codigo_marca_empresa')
        ]
