"""Snowball de citações: o motor segue o que os bons documentos
citam e quem os cita — o mesmo movimento que um pesquisador
humano faz e que o Consensus Research Agent automatiza.

Pega descobertas já validadas pelo sintetizador (status
'avaliado', ou seja, sobreviveram à triagem), resolve cada uma
no OpenAlex pelo DOI/título, e puxa referências + citantes.
Cada item volta como descoberta normal — dedup e triagem do
funil cuidam do resto.
"""
import urllib.parse

from . import base
from .. import config, db

API = "https://api.openalex.org"
TETO_ITENS = 25


def _abstract(inv):
    pos = {}
    for palavra, idxs in (inv or {}).items():
        for i in idxs:
            pos[i] = palavra
    return " ".join(pos[i] for i in sorted(pos))[:500]


def _work_item(w):
    doi = w.get("doi") or ""
    url_doc = doi or w.get("id") or ""
    return {
        "url": url_doc,
        "titulo": w.get("title") or "",
        "resumo": _abstract(w.get("abstract_inverted_index")),
        "trecho": "",
        "tipo": "paper",
        "data_pub": str(w.get("publication_year") or ""),
        "data_evento": "", "pais": "", "lingua": "en",
        "payload": {"acervo": "snowball",
                    "doi": doi,
                    "citado_por": w.get("cited_by_count")},
    }


def _openalex_id(desc):
    """Resolve a descoberta num work id do OpenAlex via DOI ou
    título. Devolve o id ('W...') ou None."""
    url = desc.get("url") or ""
    if "openalex.org/works/W" in url:
        return url.split("/works/")[-1].split("?")[0].strip("/")
    doi = ""
    if "doi.org/" in url:
        doi = url.split("doi.org/")[-1].split("?")[0].strip("/")
    if doi:
        try:
            d = base.http_json(
                f"{API}/works/https://doi.org/"
                f"{urllib.parse.quote(doi, safe='/')}")
            if d.get("id"):
                return d["id"]
        except Exception:
            pass
    titulo = (desc.get("titulo") or "").strip()
    if len(titulo) < 15:
        return None
    params = {"search": titulo, "per-page": "1",
              "select": "id,title"}
    try:
        d = base.http_json(
            API + "/works?" + urllib.parse.urlencode(params))
        res = d.get("results") or []
        if res:
            return res[0]["id"]
    except Exception:
        pass
    return None


def _adicionar(itens, vistos, w):
    """Normaliza e enfileira; item sem URL ou sem título não entra."""
    it = _work_item(w)
    if not it["url"] or not it["titulo"]:
        return
    if it["url"] in vistos:
        return
    vistos.add(it["url"])
    itens.append(it)


def coletar(fonte, con):
    """Para cada semente ainda não trabalhada, segue referências e
    citantes no OpenAlex. Semente marcada depois da tentativa: erro
    de rede não vira laço infinito, e a janela de atualização traz
    a semente de volta quando a literatura crescer."""
    sementes = db.sementes_snowball(con, config.SNOWBALL_SEMENTES,
                                    config.SNOWBALL_REFRESH_DIAS)
    if not sementes:
        return []
    itens, vistos = [], set()
    for s in sementes:
        wid = _openalex_id(s)
        if not wid:
            continue
        # referências (o que o trabalho cita)
        try:
            d = base.http_json(
                f"{API}/works/{urllib.parse.quote(wid, safe='')}"
                "?select=id,title,doi,publication_year,"
                "abstract_inverted_index,cited_by_count,"
                "referenced_works")
            for ref in (d.get("referenced_works") or [])[:3]:
                try:
                    w = base.http_json(
                        f"{API}/works/{urllib.parse.quote(ref, safe='')}"
                        "?select=id,title,doi,publication_year,"
                        "abstract_inverted_index,cited_by_count")
                    _adicionar(itens, vistos, w)
                except Exception:
                    continue
        except Exception:
            continue
        # citantes (trabalhos que citam a semente)
        try:
            d = base.http_json(
                f"{API}/works?filter=cites:{urllib.parse.quote(wid, safe='')}"
                "&per-page=4&sort=cited_by_count:desc&select=id,"
                "title,doi,publication_year,abstract_inverted_index,"
                "cited_by_count")
            for w in d.get("results") or []:
                _adicionar(itens, vistos, w)
        except Exception:
            continue
    db.snowball_marcar(con, [s["id"] for s in sementes])
    return itens[:TETO_ITENS]
