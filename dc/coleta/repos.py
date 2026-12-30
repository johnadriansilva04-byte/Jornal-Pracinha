"""Conectores de repositório e literatura — a camada que faltava:
papers com abstract (Semantic Scholar), repositórios
institucionais via OpenAIRE (inclui os RIs brasileiros),
livros open access (DOAB) e o acervo do Open Library com
busca de TEXTO COMPLETO (search/inside).

Todos gratuitos, sem chave. O vocabulário vem da tese —
mesma regra dos outros coletores: nada de lista digitada.
"""
import json
import urllib.parse

from . import acervos, base


def _termos(fonte, con):
    return acervos._termos(fonte, con)


def coletar_semantic_scholar(fonte, con):
    """Semantic Scholar — papers com abstract, DOI e OA-PDF.
    Alternativa ao OpenAlex com cobertura melhor em CS/sociais."""
    q = " OR ".join(f'"{t}"' if " " in t else t
                   for t in _termos(fonte, con)[:6])
    params = {
        "query": q, "limit": "15",
        "fields": "title,abstract,year,url,externalIds,"
                  "openAccessPdf,citationCount",
    }
    url = ("https://api.semanticscholar.org/graph/v1/paper/search?"
           + urllib.parse.urlencode(params))
    dados = base.http_json(url)
    itens = []
    for p in dados.get("data") or []:
        doi = ((p.get("externalIds") or {}).get("DOI") or "")
        pdf = ((p.get("openAccessPdf") or {}).get("url") or "")
        itens.append(acervos._item(
            pdf or p.get("url") or "",
            p.get("title") or "",
            resumo=(p.get("abstract") or "")[:500],
            tipo="paper",
            data_pub=str(p.get("year") or ""),
            extra={"acervo": "semantic-scholar", "doi": doi,
                   "citado_por": p.get("citationCount")}))
    return [i for i in itens if i["url"]]


def _oval(node, sufixo):
    """OpenAIRE JSON: valores vivem em {'$': '...'} sob chaves
    que terminam com o sufixo (title, description, url...)."""
    if isinstance(node, dict):
        for k, v in node.items():
            if (str(k).endswith(sufixo) and isinstance(v, dict)
                    and "$" in v and v["$"]):
                return str(v["$"])
            out = _oval(v, sufixo)
            if out:
                return out
    elif isinstance(node, list):
        for x in node:
            out = _oval(x, sufixo)
            if out:
                return out
    return ""


def coletar_openaire(fonte, con):
    """OpenAIRE — agrega repositórios institucionais europeus E
    brasileiros (USP, UFRGS, UFMG...). Achar tese brasileira
    sobre o tema aqui é ouro pro dossiê."""
    q = " OR ".join(_termos(fonte, con)[:5])
    params = {"format": "json", "size": "15", "keywords": q}
    url = ("https://api.openaire.eu/search/publications?"
           + urllib.parse.urlencode(params))
    dados = base.http_json(url)
    itens = []
    resultados = (((dados.get("response") or {})
                   .get("results") or {})
                  .get("result") or [])
    for r in resultados:
        meta = (((r.get("metadata") or {}).get("oaf:entity") or {})
                .get("oaf:result") or {})
        titulo = _oval(meta, "title")
        url_doc = _oval(meta, "url")
        resumo = _oval(meta, "description")
        if titulo and url_doc:
            itens.append(acervos._item(
                url_doc, titulo, resumo=resumo[:500],
                tipo="paper", extra={"acervo": "openaire"}))
    return itens[:15]


def coletar_openlibrary(fonte, con):
    """Open Library — DOIS modos: metadados de livros e a busca
    de texto completo (inside), que acha 'Barbacena' dentro de
    livros digitalizados sem ninguém saber o título."""
    q = " OR ".join(f'"{t}"' if " " in t else t
                   for t in _termos(fonte, con)[:6])
    itens = []
    # 1) metadados
    params = {"q": q, "limit": "12", "fields":
              "title,author_name,first_publish_year,ia,key"}
    try:
        dados = base.http_json(
            "https://openlibrary.org/search.json?"
            + urllib.parse.urlencode(params))
        for doc in dados.get("docs") or []:
            iid = (doc.get("ia") or [""])[0] if doc.get("ia") else ""
            chave = doc.get("key") or ""
            url_doc = (("https://archive.org/details/" + iid)
                       if iid else
                       ("https://openlibrary.org" + chave
                        if chave else ""))
            if not url_doc:
                continue
            autores = ", ".join(
                (doc.get("author_name") or [])[:3])
            itens.append(acervos._item(
                url_doc,
                (doc.get("title") or "") +
                (f" — {autores}" if autores else ""),
                tipo="livro",
                data_pub=str(doc.get("first_publish_year") or ""),
                extra={"acervo": "openlibrary"}))
    except Exception:
        pass
    # 2) texto completo: trecho onde o termo aparece de verdade
    try:
        dados = base.http_json(
            "https://openlibrary.org/search/inside.json?"
            + urllib.parse.urlencode({"q": q}))
        for h in ((dados.get("hits") or {}).get("hits") or []):
            ed = h.get("edition") or {}
            texto = " ".join(h.get("text") or [])[:400]
            if not texto:
                continue
            iid = ((ed.get("ocaid") or ed.get("key") or "")
                   .replace("/books/", "").strip("/"))
            url_doc = ("https://archive.org/details/" + iid
                       if iid else "")
            if not url_doc:
                continue
            itens.append(acervos._item(
                url_doc,
                (ed.get("title") or "") + " (trecho)",
                resumo=texto, trecho=texto,
                tipo="livro", extra={"acervo": "openlibrary-inside"}))
    except Exception:
        pass
    return itens[:15]


def coletar_doab(fonte, con):
    """DOAB — Directory of Open Access Books. Monografias
    acadêmicas completas e grátis — a camada 'livro' da tese."""
    q = " ".join(_termos(fonte, con)[:5])
    params = {"query": q, "page": "1", "sort": "relevance"}
    url = ("https://directory.doabooks.org/rest/search?"
           + urllib.parse.urlencode(params))
    dados = base.http_json(url)
    itens = []
    for it in dados.get("items") or []:
        bib = it.get("bibjson") or {}
        titulo = bib.get("title") or ""
        if not titulo:
            continue
        autores = ", ".join(
            (a.get("name") or "") for a in
            (bib.get("author") or [])[:3] if a.get("name"))
        itens.append(acervos._item(
            it.get("url") or "",
            titulo + (f" — {autores}" if autores else ""),
            resumo=(bib.get("abstract") or "")[:500],
            tipo="livro",
            data_pub=str(bib.get("year") or ""),
            extra={"acervo": "doab"}))
    return [i for i in itens if i["url"]]
