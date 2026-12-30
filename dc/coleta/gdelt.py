"""GDELT DOC 2 API — notícias e eventos do mundo inteiro.

A consulta NÃO é lista digitada: sai do vocabulário que o motor
lê dos artigos do doutor (palavras-chave, seções, nomes citados).
Se a tese fala de Barbacena, a busca por Barbacena aparece sozinha.

Três instâncias com o mesmo vocabulário e recortes diferentes:
  gdelt-br      — só imprensa em português, janela curta;
  gdelt-global  — sem filtro de idioma, janela maior;
  gdelt-casos   — só os nomes próprios citados na tese, janela
                  longa (caso histórico não é notícia de ontem).
Sem chave, limite de ~1 req/5s — o intervalo do conector já
respeita isso.
"""
import time
import urllib.error
import urllib.parse

from . import base

API = "https://api.gdeltproject.org/api/v2/doc/doc"

# recorte por instância: idioma e janela
RECORTE = {
    "gdelt-br": {"sourcelang": "portuguese", "timespan": "2d"},
    "gdelt-global": {"timespan": "7d"},
    "gdelt-casos": {"timespan": "30d"},
}


def _consulta(fonte, con):
    from .. import vocabulario
    if fonte["nome"] != "gdelt-casos":
        return vocabulario.consulta(con, n=8)
    # casos: o acervo de nomes é maior que a cota, então cada
    # janela de 12h varre um pedaço diferente da lista
    volta = int(time.time() // 43200)
    return vocabulario.consulta(con, n=8, nomes_proprios=True,
                                volta=volta)


def coletar(fonte, con):
    """Devolve itens normalizados; a consulta vem da tese."""
    recorte = RECORTE.get(fonte["nome"])
    if not recorte:
        return []
    params = {
        "query": _consulta(fonte, con),
        "mode": "artlist",
        "maxrecords": "50",
        "format": "json",
        "sort": "datedesc",
        **recorte,
    }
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
