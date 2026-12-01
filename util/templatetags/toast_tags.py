import json
from django import template

register = template.Library()  # já deve existir no arquivo, não duplique

@register.filter
def toast_json(lista, tag="error"):
    texto = "<br>".join(str(m) for m in lista)
    return json.dumps([{"text": texto, "tag": tag}])