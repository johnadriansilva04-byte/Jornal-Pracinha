"""DOU — Diário Oficial da União.

A busca pública do in.gov.br embute os resultados num bloco
<script id="..._params"> com JSON {jsonArray:[...]}. Cada item tem
urlTitle, title, pubDate, pubName (DO1/DO2/DO3) e content.
URL final: https://www.in.gov.br/web/dou/-/{urlTitle}
"""
import json
import re
import urllib.parse

from . import base

BUSCA = "https://www.in.gov.br/consulta/-/buscar/dou"
RE_PARAMS = re.compile(
    r'<script id="_br_com_seatecnologia_in_buscadou_'
    r'BuscaDouPortlet_params"[^>]*>(.*?)</script>', re.S)
RE_TAG = re.compile(r"<[^>]+>")


def _termos(con):
    from .. import db
    return db.conceitos_tese(con)


def _limpa(html):
    return re.sub(r"\s+", " ", RE_TAG.sub(" ", html or "")).strip()


def coletar(fonte, con):
    itens = []
    for termo in _termos(con)[:6]:
        url = (f"{BUSCA}?q={urllib.parse.quote(termo)}"
               f"&s=todos&delta=15&sortType=0")
        try:
            html = base.http_text(url, timeout=25)
        except Exception as exc:
            print(f"[dou] busca '{termo}' falhou: {exc}", flush=True)
            continue
        m = RE_PARAMS.search(html)
        if not m:
            continue
        try:
            dados = json.loads(m.group(1))
        except Exception:
            continue
        for hit in (dados.get("jsonArray") or []):
            url_title = hit.get("urlTitle") or ""
            if not url_title:
                continue
            dd = str(hit.get("displayDate") or "")
            data = (f"{dd[:4]}-{dd[4:6]}-{dd[6:8]}"
                    if len(dd) >= 8 else "")
            itens.append({
                "url": f"https://www.in.gov.br/web/dou/-/{url_title}",
                "titulo": _limpa(hit.get("title")),
                "resumo": "",
                "trecho": _limpa(hit.get("content"))[:500],
                "tipo": "legislacao",
                "data_pub": data,
                "data_evento": "",
                "pais": "BR",
                "lingua": "pt",
                "payload": {"secao": hit.get("pubName"),
                            "tipo_ato": hit.get("artType"),
                            "edicao": hit.get("editionNumber"),
                            "pagina": hit.get("numberPage"),
                            "termo_busca": termo},
            })
    vistos, saida = set(), []
    for i in itens:
        if i["url"] not in vistos:
            vistos.add(i["url"])
            saida.append(i)
    return saida
