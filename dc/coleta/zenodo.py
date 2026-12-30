"""Zenodo — repositório de papers e preprints com DOI.

API pública sem chave: /api/records?q=...&sort=mostrecent.
Cobre os artigos do doutor (preprints próprios) e a literatura
científica que cita ou toca os conceitos da tese.
"""
import urllib.parse

from . import base

API = "https://zenodo.org/api/records"


def _query(con):
    from .. import db
    conceitos = db.conceitos_tese(con)
    # Zenodo aceita OR entre termos; conceitos compostos vão com aspas
    partes = []
    for c in conceitos[:8]:
        partes.append(f'"{c}"' if " " in c else c)
    return " OR ".join(partes) if partes else "eugenics"


def coletar(fonte, con):
    params = {
        "q": _query(con),
        "size": "25",
        "sort": "mostrecent",
        "type": "publication",
    }
    dados = base.http_json(f"{API}?{urllib.parse.urlencode(params)}")
    itens = []
    for rec in (dados.get("hits", {}).get("hits") or []):
        meta = rec.get("metadata") or {}
        titulo = meta.get("title") or ""
        doi = meta.get("doi") or ""
        url = (f"https://doi.org/{doi}" if doi
               else (rec.get("links", {}).get("html") or ""))
        if not url:
            continue
        autores = ", ".join(
            (a.get("person_or_org") or {}).get("name", "")
            for a in (meta.get("creators") or [])[:3])
        desc = base_re = ""
        d = meta.get("description") or ""
        import re as _re
        desc = _re.sub(r"<[^>]+>", " ", d)[:400]
        itens.append({
            "url": url,
            "titulo": titulo,
            "resumo": f"Autores: {autores}" if autores else "",
            "trecho": " ".join(desc.split())[:500],
            "tipo": "artigo_cientifico",
            "data_pub": (meta.get("publication_date") or "")[:10],
            "data_evento": "",
            "pais": "",
            "lingua": "en",
            "payload": {"doi": doi,
                        "zenodo_id": rec.get("id"),
                        "tipo_doc": meta.get("resource_type", {}).get(
                            "title", "")},
        })
    return itens
