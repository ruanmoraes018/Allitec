from django import forms
from estoques.models import Estoque
from transferencias.models import TransferenciaEstoque
from filiais.models import Filial, FilialEstoque

c = "form-control form-control-sm border-dark-subtle"
s = "form-select form-select-sm border-dark-subtle"

class TransferenciaEstoqueForm(forms.ModelForm):
    filial_origem = forms.ChoiceField(label='Filial de Origem', widget=forms.Select(attrs={'class': f'{s} select2-filial'}))
    estoque_origem = forms.ChoiceField(label='Estoque de Origem', required=False, widget=forms.Select(attrs={'class': f'{s} select2-estoque-transf'}))
    filial_destino = forms.ChoiceField(label='Filial de Destino', widget=forms.Select(attrs={'class': f'{s} select2-filial'}))
    estoque_destino = forms.ChoiceField(label='Estoque de Destino', required=False, widget=forms.Select(attrs={'class': f'{s} select2-estoque-transf'}))
    observacao = forms.CharField(label='Observação', required=False, max_length=255, widget=forms.TextInput(attrs={'class': f'{c} text-uppercase'}))

    class Meta:
        model = TransferenciaEstoque
        fields = ('filial_origem', 'estoque_origem', 'filial_destino', 'estoque_destino', 'observacao')

    def obter_estoque_padrao(self, filial):
        config = (FilialEstoque.objects.select_related('estoque_padrao').filter(filial=filial).first())
        if not config:
            return None
        estoque = config.estoque_padrao
        if not estoque:
            return None
        if estoque.filial_id != filial.pk:
            return None
        if estoque.empresa_id != self.empresa.pk:
            return None
        return estoque

    def __init__(self, *args, **kwargs):
        self.empresa = kwargs.pop('empresa', None)
        self.user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs)
        if (not self.empresa and self.instance and self.instance.pk and getattr(self.instance, 'empresa', None)):
            self.empresa = self.instance.empresa
        if self.empresa:
            # Disponibiliza a empresa para as validações do Model
            self.instance.empresa = self.empresa
            filiais = Filial.objects.filter(empresa=self.empresa).order_by('codigo')
            estoques = Estoque.objects.filter(filial__empresa=self.empresa).select_related('filial').order_by('codigo')
            op_fil = [('', 'Escolha uma Filial')] + [(str(f.codigo), f.fantasia.upper()) for f in filiais]
            op_est = [('', 'Selecione um estoque')] + [(str(e.pk), str(e).upper()) for e in estoques]
            self.fields['filial_origem'].choices = op_fil
            self.fields['filial_destino'].choices = op_fil
            self.fields['estoque_origem'].choices = op_est
            self.fields['estoque_destino'].choices = op_est
            if self.instance and self.instance.pk:
                # Edição: preserva os valores já registrados
                for campo in ('filial_origem','filial_destino',):
                    obj = getattr(self.instance, campo, None)
                    if obj:
                        self.initial[campo] = str(obj.codigo)
                for campo in ('estoque_origem','estoque_destino',):
                    obj = getattr(self.instance, campo, None)
                    if obj:
                        self.initial[campo] = str(obj.pk)
            elif self.user and self.user.filial_user_id:
                # Novo registro: define a filial do usuário como origem
                filial = self.user.filial_user
                self.initial['filial_origem'] = str(filial.codigo)
                # Seleciona o estoque padrão da filial
                estoque = self.obter_estoque_padrao(filial)
                if estoque:
                    self.initial['estoque_origem'] = str(estoque.pk)
        else:
            for campo, txt in (('filial_origem', 'Escolha uma Filial'),('filial_destino', 'Escolha uma Filial'),('estoque_origem', 'Selecione um estoque'),('estoque_destino', 'Selecione um estoque'),):
                self.fields[campo].choices = [('', txt)]

    def clean(self):
        cleaned_data = super().clean()
        campos_select = {
            'filial_origem': (Filial, 'Filial de origem', {}),'filial_destino': (Filial, 'Filial de destino', {}),'estoque_origem': (Estoque, 'Estoque de origem', {'filial__empresa': self.empresa}),
            'estoque_destino': (Estoque, 'Estoque de destino', {'filial__empresa': self.empresa}),
        }
        for nome, (model, descricao, filtros) in campos_select.items():
            valor = cleaned_data.get(nome)
            if not valor:
                continue
            filtros = filtros.copy()
            if model == Filial:
                filtros['empresa'] = self.empresa
            try:
                cleaned_data[nome] = model.objects.get(pk=valor,**filtros)
            except model.DoesNotExist:
                self.add_error(nome,f'{descricao} inválido ou não pertence à empresa.')
        for lado in ('origem', 'destino'):
            filial = cleaned_data.get(f'filial_{lado}')
            estoque = cleaned_data.get(f'estoque_{lado}')
            if filial and estoque and estoque.filial_id != filial.pk:
                self.add_error(f'estoque_{lado}', 'Este estoque não pertence à filial selecionada.')
        return cleaned_data