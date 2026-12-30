"""Conectores de acervo: o conhecimento já canonizado.

A base do datacenter não é notícia — é o que já foi aprovado:
livros digitalizados (archive.org, Google Books, HathiTrust),
papers (OpenAlex, DOAJ, Europe PMC, SciELO) e as fontes que o
doutor apontou (eugenia, FEB, direito de petição...).
Sem chave em nenhum; rate limit gentil.
"""
import json
import urllib.parse

from . import base

# Termos de busca: vocabulário da tese + temas que o doutor citou.
TERMOS = [
    "eugenia", "eugenics", "higiene racial", "esterilização",
    "discriminação institucional", "exclusão social",
    "direito de petição", "Defensoria Pública",
    "Força Expedicionária Brasileira", "vitimologia",
    "biopolítica", "escravidão moderna", "ônus probatório",
]

# Casos concretos que o doutor já conhece — busca direcionada.
from ..config import CASOS_CONHECIDOS as _CASOS
TERMOS += [c for c in _CASOS if c not in TERMOS]


def _item(url, titulo, resumo="", trecho="", tipo="documento",
          data_pub="", extra=None):
    return {
        "url": url, "titulo": titulo, "resumo": resumo,
        "trecho": trecho, "tipo": tipo, "data_pub": data_pub,
        "data_evento": "", "pais": "", "lingua": "pt",
        "payload": extra or {},
    }


def _termos(fonte):
    """Cada fonte usa uma fatia dos termos (por idioma/escopo)."""
    todos = list(_CASOS) + TERMOS
    nome = fonte["nome"]
    if nome.endswith("-en"):
        return ["eugenics", "institutional discrimination",
                "sterilization", "biopolitics", "petitioner rights"]
    if nome.endswith("-br"):
        return ["eugenia", "higiene racial", "esterilização",
                "exclusão social", "direito de petição"]
    return todos


def coletar_archive_org(fonte, con):
    """archive.org advancedsearch — livros, documentos e textos
    completos digitalizados. O acervo histórico de verdade."""
    q = " OR ".join(f'"{t}"' for t in _termos(fonte)[:6])
    params = {
        "q": f"({q}) AND mediatype:texts",
        "fl[]": ["identifier", "title", "creator", "year",
                 "description"],
        "rows": "20", "output": "json",
        "sort[]": "downloads desc",
    }
    url = ("https://archive.org/advancedsearch.php?"
           + urllib.parse.urlencode(params, doseq=True))
    dados = base.http_json(url)
    itens = []
    for doc in (dados.get("response") or {}).get("docs") or []:
        ident = doc.get("identifier") or ""
        titulo = doc.get("title") or ident
        desc = doc.get("description") or ""
        if isinstance(desc, list):
            desc = " ".join(str(x) for x in desc)
        itens.append(_item(
            f"https://archive.org/details/{ident}",
            titulo,
            resumo=str(desc)[:500],
            tipo="livro",
            data_pub=str(doc.get("year") or ""),
            extra={"acervo": "archive.org", "identifier": ident,
                   "criador": doc.get("creator")}))
    return itens


def coletar_google_books(fonte, con):
    """Google Books volumes API — catálogo mundial de livros,
    incluindo os clássicos da eugenia brasileira."""
    itens = []
    for termo in _termos(fonte)[:4]:
        params = {"q": termo, "maxResults": "10",
                  "langRestrict": "pt" if fonte["nome"].endswith(
                      "-br") else ""}
        url = ("https://www.googleapis.com/books/v1/volumes?"
               + urllib.parse.urlencode(
                   {k: v for k, v in params.items() if v}))
        try:
            dados = base.http_json(url)
        except Exception:
            continue
        for vol in dados.get("items") or []:
            vi = vol.get("volumeInfo") or {}
            itens.append(_item(
                vi.get("infoLink") or vol.get("selfLink") or "",
                vi.get("title") or "",
                resumo=(vi.get("description") or "")[:500],
                tipo="livro",
                data_pub=vi.get("publishedDate") or "",
                extra={"acervo": "google_books",
                       "autores": vi.get("authors"),
                       "editora": vi.get("publisher"),
                       "isbn": (vi.get("industryIdentifiers")
                                or [{}])[0].get("identifier")}))
    return [i for i in itens if i["url"]]


def coletar_hathitrust(fonte, con):
    """HathiTrust bibliographic API — acervo de livros em domínio
    público (onde a eugenia histórica vive)."""
    itens = []
    for termo in _termos(fonte)[:3]:
        url = ("https://catalog.hathitrust.org/api/volumes/full/"
               "title/" + urllib.parse.quote(termo) + ".json")
        try:
            dados = base.http_json(url)
        except Exception:
            continue
        for rec in (dados.get("records") or {}).values():
            for item in (rec.get("items") or []):
                titulo = ((item.get("titles") or [""])[0])
                ident = item.get("htid") or ""
                if not titulo or not ident:
                    continue
                itens.append(_item(
                    f"https://babel.hathitrust.org/cgi/pt?id={ident}",
                    titulo,
                    tipo="livro",
                    data_pub=str((item.get("publishDates")
                                  or [""])[0]),
                    extra={"acervo": "hathitrust", "htid": ident,
                           "criador": (item.get("authors")
                                       or [""])[0]}))
    return itens


def coletar_openalex(fonte, con):
    """OpenAlex — índice aberto de papers ( sucessor do que o
    Crossref faz, mas com abstracts e citado-por)."""
    q = " OR ".join(_termos(fonte)[:6])
    params = {"search": q, "per-page": "20",
              "select": "id,title,publication_year,doi,"
                        "primary_location,abstract_inverted_index",
              "sort": "cited_by_count:desc"}
    url = ("https://api.openalex.org/works?"
           + urllib.parse.urlencode(params))
    dados = base.http_json(url)
    itens = []
    for w in dados.get("results") or []:
        doi = w.get("doi") or ""
        url_doc = doi or w.get("id") or ""
        # reconstrói abstract do inverted index (barato)
        inv = w.get("abstract_inverted_index") or {}
        pos = {}
        for palavra, idxs in inv.items():
            for i in idxs:
                pos[i] = palavra
        resumo = " ".join(pos[i] for i in sorted(pos))[:500]
        itens.append(_item(
            url_doc, w.get("title") or "", resumo=resumo,
            tipo="paper",
            data_pub=str(w.get("publication_year") or ""),
            extra={"acervo": "openalex",
                   "doi": doi,
                   "citado_por": w.get("cited_by_count")}))
    return [i for i in itens if i["url"]]


def coletar_doaj(fonte, con):
    """DOAJ — diretório de journals open access; artigos com
    revisão por pares e acesso livre."""
    q = " OR ".join(_termos(fonte)[:5])
    params = {"q": q, "pageSize": "20",
              "sort": "created_date:desc"}
    url = ("https://doaj.org/api/search/articles/"
           + urllib.parse.quote(q) + "?" + urllib.parse.urlencode(
               {"pageSize": "20"}))
    try:
        dados = base.http_json(url)
    except Exception:
        return []
    itens = []
    for r in (dados.get("results") or []):
        b = r.get("bibjson") or {}
        link = ""
        for l in b.get("link") or []:
            if l.get("type") == "fulltext":
                link = l.get("url") or ""
                break
        itens.append(_item(
            link or (b.get("journal", {}) or {}).get("id", ""),
            b.get("title") or "",
            resumo=" ".join(b.get("abstract", "") if isinstance(
                b.get("abstract"), str) else [])[:500],
            tipo="paper",
            data_pub=(b.get("month") or "") + "/"
                      + str(b.get("year") or ""),
            extra={"acervo": "doaj",
                   "journal": (b.get("journal") or {}).get("title"),
                   "autores": [a.get("name") for a in
                               (b.get("author") or [])[:3]]}))
    return [i for i in itens if i["url"]]


def coletar_europe_pmc(fonte, con):
    """Europe PMC — papers com texto completo aberto."""
    q = " OR ".join(_termos(fonte)[:5])
    params = {"query": q, "format": "json", "pageSize": "15",
              "resultType": "core", "sort": "CITED desc"}
    url = ("https://www.ebi.ac.uk/europepmc/webservices/rest/"
           "search?" + urllib.parse.urlencode(params))
    try:
        dados = base.http_json(url)
    except Exception:
        return []
    itens = []
    for r in (dados.get("resultList") or {}).get("result") or []:
        pmcid = r.get("pmcid") or ""
        link = (f"https://europepmc.org/articles/{pmcid}"
                if pmcid else r.get("doi") or "")
        itens.append(_item(
            link, r.get("title") or "",
            resumo=(r.get("abstractText") or "")[:500],
            tipo="paper",
            data_pub=r.get("pubYear") or "",
            extra={"acervo": "europe_pmc",
                   "doi": r.get("doi"),
                   "journal": r.get("journalTitle"),
                   "citado_por": r.get("citedByCount")}))
    return [i for i in itens if i["url"]]
