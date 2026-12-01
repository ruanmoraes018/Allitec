from django import forms
from estoques.models import Estoque
from transferencias.models import TransferenciaEstoque
from filiais.models import Filial

c = "form-control form-control-sm border-dark-subtle"
s = "form-select form-select-sm border-dark-subtle"

class TransferenciaEstoqueForm(forms.ModelForm):
    filial_origem = forms.ChoiceField(label='Filial de Origem', widget=forms.Select(attrs={'class': f'{s} select2-filial'}))
    estoque_origem = forms.ChoiceField(label='Estoque de Origem', required=False, widget=forms.Select(attrs={'class': f'{s} select2-estoque'}))
    filial_destino = forms.ChoiceField(label='Filial de Destino', widget=forms.Select(attrs={'class': f'{s} select2-filial'}))
    estoque_destino = forms.ChoiceField(label='Estoque de Destino', required=False, widget=forms.Select(attrs={'class': f'{s} select2-estoque'}))
    observacao = forms.CharField(label='Observação', required=False, max_length=255, widget=forms.TextInput(attrs={'class': f'{c} text-uppercase'}))

    class Meta:
        model = TransferenciaEstoque
        fields = ('filial_origem', 'estoque_origem', 'filial_destino', 'estoque_destino', 'observacao')

    def __init__(self, *args, **kwargs):
        self.empresa = kwargs.pop('empresa', None)
        self.user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs)
        if not self.empresa and self.instance and self.instance.pk and getattr(self.instance, 'empresa', None):
            self.empresa = self.instance.empresa

        if self.empresa:
            # O Model.clean() usa instance.empresa_id; como 'empresa' não é campo do form, setamos aqui
            self.instance.empresa = self.empresa

            filiais = Filial.objects.filter(empresa=self.empresa)
            estoques = Estoque.objects.filter(filial__empresa=self.empresa)
            op_fil = [('', 'Escolha uma Filial')] + [(str(f.codigo), f.fantasia.upper()) for f in filiais]
            op_est = [('', 'Estoque padrão da filial')] + [(str(e.codigo), str(e).upper()) for e in estoques]
            self.fields['filial_origem'].choices = op_fil
            self.fields['filial_destino'].choices = op_fil
            self.fields['estoque_origem'].choices = op_est
            self.fields['estoque_destino'].choices = op_est

            if self.instance and self.instance.pk:
                for campo in ('filial_origem', 'estoque_origem', 'filial_destino', 'estoque_destino'):
                    obj = getattr(self.instance, campo, None)
                    if obj: self.initial[campo] = str(obj.codigo)
            elif self.user and getattr(self.user, 'filial_user', None):
                # Criação: pré-seleciona a filial do usuário como origem (e o estoque padrão dela)
                fil = self.user.filial_user
                self.initial['filial_origem'] = str(fil.codigo)
                padrao = TransferenciaEstoque._estoque_padrao(fil)
                if padrao: self.initial['estoque_origem'] = str(padrao.codigo)
        else:
            for campo, txt in (('filial_origem', 'Escolha uma Filial'), ('filial_destino', 'Escolha uma Filial'),
                               ('estoque_origem', 'Estoque padrão da filial'), ('estoque_destino', 'Estoque padrão da filial')):
                self.fields[campo].choices = [('', txt)]

    def clean(self):
        cleaned_data = super().clean()
        campos_select = {
            'filial_origem': (Filial, 'Filial de origem', {}),
            'filial_destino': (Filial, 'Filial de destino', {}),
            'estoque_origem': (Estoque, 'Estoque de origem', {'filial__empresa': self.empresa}),
            'estoque_destino': (Estoque, 'Estoque de destino', {'filial__empresa': self.empresa}),
        }
        for nome_campo, (model_classe, nome_exibicao, filtro) in campos_select.items():
            codigo = cleaned_data.get(nome_campo)
            if not codigo:
                continue
            if not filtro:
                filtro = {'empresa': self.empresa}
            try:
                cleaned_data[nome_campo] = model_classe.objects.get(codigo=codigo, **filtro)
            except model_classe.DoesNotExist:
                self.add_error(nome_campo, f"{nome_exibicao} inválido(a) para esta empresa.")
        return cleaned_data