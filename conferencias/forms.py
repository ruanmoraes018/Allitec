from django import forms

from filiais.models import Filial
from produtos.models import Grupo
from estoques.models import Estoque
from .models import ConferenciaEstoque


c = "form-control form-control-sm border-dark-subtle"
s = "form-select form-select-sm border-dark-subtle"


class AberturaConferenciaForm(forms.Form):

    filial = forms.ChoiceField(
        label='Filial',
        widget=forms.Select(attrs={'class': s})
    )

    estoque = forms.ChoiceField(
        label='Estoque',
        widget=forms.Select(attrs={'class': s})
    )

    tipo = forms.ChoiceField(
        choices=ConferenciaEstoque.TIPO_CHOICES,
        label='Tipo de conferência',
        widget=forms.Select(attrs={'class': s})
    )

    grupos = forms.ModelMultipleChoiceField(
        queryset=Grupo.objects.none(),
        required=False,
        label='Grupos de produtos',
        widget=forms.SelectMultiple(attrs={
            'class': 'form-select form-select-sm border-dark-subtle select2',
            'id': 'id_grupos',
            'data-placeholder': 'Selecione os grupos de produtos...'
        })
    )

    observacao = forms.CharField(
        required=False,
        label='Observações',
        widget=forms.Textarea(attrs={
            'class': f'{c} text-uppercase',
            'rows': 3,
            'placeholder': 'Observações sobre a conferência...'
        })
    )

    def __init__(self, *args, **kwargs):
        self.empresa = kwargs.pop('empresa', None)
        super().__init__(*args, **kwargs)

        if self.empresa:
            filiais = Filial.objects.filter(empresa=self.empresa).order_by('fantasia')
            estoques = Estoque.objects.filter(empresa=self.empresa).select_related('filial')

            self.fields['filial'].choices = [('', 'Escolha uma Filial')] + [
                (str(f.codigo), f.fantasia.upper()) for f in filiais
            ]
            self.fields['estoque'].choices = [('', 'Escolha um Estoque')] + [
                (str(e.codigo), f'{e.descricao.upper()} - {e.filial.fantasia.upper()}')
                for e in estoques
            ]
            self.fields['grupos'].queryset = (
                Grupo.objects
                .filter(produto__empresa_id=self.empresa.pk)
                .distinct()
                .order_by('pk')
            )
        else:
            self.fields['filial'].choices = [('', 'Escolha uma Filial')]
            self.fields['estoque'].choices = [('', 'Escolha um Estoque')]

    def clean(self):
        cleaned_data = super().clean()

        tipo = cleaned_data.get('tipo')
        grupos = cleaned_data.get('grupos')

        # Converte código -> objeto (mesmo padrão do ClienteForm)
        campos = {
            'filial': (Filial, 'Filial'),
            'estoque': (Estoque, 'Estoque'),
        }
        for nome_campo, (model_classe, nome_exibicao) in campos.items():
            codigo = cleaned_data.get(nome_campo)
            if codigo:
                try:
                    cleaned_data[nome_campo] = model_classe.objects.get(
                        codigo=codigo, empresa=self.empresa
                    )
                except model_classe.DoesNotExist:
                    self.add_error(nome_campo, f'{nome_exibicao} inválido(a) para esta empresa.')

        filial = cleaned_data.get('filial')
        estoque = cleaned_data.get('estoque')

        # Vínculo entre filial e estoque (só valida se ambos já viraram objeto)
        if isinstance(filial, Filial) and isinstance(estoque, Estoque):
            if estoque.filial_id != filial.pk:
                self.add_error('estoque', 'O estoque selecionado não pertence à filial escolhida.')

        # Conferência parcial / geral
        if tipo == ConferenciaEstoque.PARCIAL:
            if not grupos:
                self.add_error('grupos', 'Selecione pelo menos um grupo de produtos.')
        elif tipo == ConferenciaEstoque.GERAL:
            cleaned_data['grupos'] = None

        return cleaned_data