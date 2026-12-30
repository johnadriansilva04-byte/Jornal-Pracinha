"""GDELT DOC 2 API — notícias e eventos do mundo inteiro.

Duas instâncias: gdelt-global (inglês/internacional, termos da
tes e temas afins) e gdelt-br (português/Brasil). Sem chave, limite
de ~1 req/5s — o intervalo do conector já respeita isso.
"""
import urllib.parse

from . import base

API = "https://api.gdeltproject.org/api/v2/doc/doc"

# Consultas derivadas dos conceitos da tese — o GDELT aceita OR.
# Consultas enxutas: termo genérico demais ("legislação",
# "direitos humanos") fazia o GDELT devolver milhares de resultados
# e estourar o rate limit. Só vocabulário da tese.
CONSULTAS = {
    "gdelt-global": (
        "(eugenics OR eugenic OR sterilization OR "
        "\"institutional discrimination\" OR "
        "\"population control\")"),
    "gdelt-br": (
        "(eugenia OR esterilização OR \"exclusão social\" OR "
        "\"discriminação institucional\" OR "
        "\"violência institucional\")"),
    "gdelt-casos": (
        "(Barbacena OR \"Colônia de Barbacena\" OR "
        "\"Força Expedicionária Brasileira\" OR pracinhas OR "
        "FEB OR vitimologia OR \"direito de petição\" OR "
        "\"Liga de Higiene Mental\")"),
}


def coletar(fonte, con):
    """Devolve itens normalizados; grava cursor com a data da mais
    antiga vista pra próxima busca ser incremental."""
    consulta = CONSULTAS.get(fonte["nome"])
    if not consulta:
        return []
    params = {
        "query": consulta,
        "mode": "artlist",
        "maxrecords": "50",
        "format": "json",
        "timespan": "2d",
        "sort": "datedesc",
    }
    import time
    import urllib.error
    url = f"{API}?{urllib.parse.urlencode(params)}"
    for tentativa in range(3):
        try:
            dados = base.http_json(url)
            break
        except urllib.error.HTTPError as exc:
            if exc.code != 429 or tentativa == 2:
                raise
            time.sleep(20)  # GDELT: 1 req a cada 5s; 429 pede espera
    else:
        return []
    itens = []
    for art in (dados.get("articles") or []):
        itens.append({
            "url": art.get("url") or "",
            "titulo": art.get("title") or "",
            "resumo": "",
            "trecho": "",
            "tipo": "noticia",
            "data_pub": base.data_de_iso(art.get("seendate")),
            "data_evento": "",
            "pais": art.get("sourcecountry") or "",
            "lingua": art.get("language") or "",
            "payload": {
                "dominio": art.get("domain"),
                "imagem": art.get("socialimage"),
                "fonte_gdelt": fonte["nome"],
            },
        })
    return [i for i in itens if i["url"]]
