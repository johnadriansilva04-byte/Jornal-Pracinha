"""Zenodo próprio — vigia o acervo de evidências do doutor.

O record 24755871 é o repositório onde ele arquiva certidões,
processos e PDFs probatórios. Se entrar arquivo novo, vira
descoberta na hora — evidência nova sem ninguém pedir.
"""
from . import base

RECORDE = "24755871"
API = f"https://zenodo.org/api/records/{RECORDE}"


def coletar(fonte, con):
    dados = base.http_json(API, timeout=25)
    meta = dados.get("metadata") or {}
    itens = []
    for arq in (dados.get("files") or []):
        nome = arq.get("key") or ""
        url = arq.get("links", {}).get("self") or ""
        if not (nome and url):
            continue
        itens.append({
            "url": url,
            "titulo": f"[acervo do doutor] {nome}",
            "resumo": meta.get("title") or "",
            "trecho": (meta.get("description") or "")[:400],
            "tipo": "evidencia_propria",
            "data_pub": (meta.get("publication_date") or "")[:10],
            "data_evento": "",
            "pais": "BR",
            "lingua": "pt",
            "payload": {"zenodo_record": RECORDE,
                        "arquivo": nome,
                        "tamanho": arq.get("size")},
        })
    return itens
