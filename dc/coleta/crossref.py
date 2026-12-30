"""Crossref — índice de DOIs do mundo (periódicos, livros, acts).

API pública sem chave: api.crossref.org/works?query=...
Todo resultado já nasce com DOI resolvível — citação perfeita.
"""
import urllib.parse

from . import base

API = "https://api.crossref.org/works"


def _query(con):
    from .. import db
    conceitos = db.conceitos_tese(con)
    return " ".join(conceitos[:8]) or "eugenics"


def coletar(fonte, con):
    params = {
        "query": _query(con),
        "rows": "20",
        "sort": "published",
        "order": "desc",
        "select": "DOI,title,abstract,author,published,URL,type,"
                  "container-title",
    }
    dados = base.http_json(f"{API}?{urllib.parse.urlencode(params)}")
    itens = []
    for w in (dados.get("message", {}).get("items") or []):
        titulo = " ".join(w.get("title") or [""])
        doi = w.get("DOI") or ""
        if not (titulo and doi):
            continue
        autores = ", ".join(
            ((a.get("family") or "") + " " + (a.get("given") or ""))
            .strip() for a in (w.get("author") or [])[:3])
        import re as _re
        resumo = _re.sub(r"<[^>]+>", " ", w.get("abstract") or "")
        pub = ((w.get("published", {}).get("date-parts") or [])
               or [[None]])[0] or [None]
        pub = list(pub) + [1] * (3 - len(pub))
        data = (f"{pub[0]:04d}-{int(pub[1] or 1):02d}-"
                f"{int(pub[2] or 1):02d}" if pub[0] else "")
        itens.append({
            "url": f"https://doi.org/{doi}",
            "titulo": titulo.strip(),
            "resumo": autores,
            "trecho": " ".join(resumo.split())[:500],
            "tipo": "artigo_cientifico",
            "data_pub": data,
            "data_evento": "",
            "pais": "",
            "lingua": "",
            "payload": {"doi": doi, "tipo_doc": w.get("type", ""),
                        "revista": " ".join(w.get("container-title")
                                          or [""])},
        })
    return itens
