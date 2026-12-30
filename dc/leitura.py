"""Leitor de documentos sob demanda.

O sintetizador não se contenta com título+trecho: quando um item
vai pra LLM, a gente baixa a página, limpa o HTML e manda um
excerto do conteúdo real. Falhou? Cai pro metadado — a coleta
nunca trava por causa de um site chato.
"""
import re
import urllib.request

from . import config

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
      "DatacenterPracinha/0.1 (+pesquisa)")
MAX_BYTES = 400_000
EXCERTO = 2200

_TAG = re.compile(r"<[^>]+>")
_SCRIPT = re.compile(
    r"<(script|style|noscript|svg)[^>]*>.*?</\1>", re.S | re.I)
_ESPACO = re.compile(r"\s+")


def excerto(url, limite=EXCERTO):
    """Devolve texto limpo da página ou '' se não der."""
    if not url or not url.startswith("http"):
        return ""
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": UA,
            "Accept": "text/html,application/xhtml+xml",
        })
        with urllib.request.urlopen(req, timeout=12) as r:
            ctype = (r.headers.get("Content-Type") or "")
            if "html" not in ctype and "text" not in ctype:
                return ""  # pdf/binário: fase de arquivamento
            bruto = r.read(MAX_BYTES)
    except Exception:
        return ""
    txt = bruto.decode("utf-8", errors="ignore")
    txt = _SCRIPT.sub(" ", txt)
    txt = _TAG.sub(" ", txt)
    import html as _html
    txt = _html.unescape(txt)
    txt = _ESPACO.sub(" ", txt).strip()
    return txt[:limite]


def enriquece(item):
    """Acrescenta 'conteudo' ao item se a página abrir."""
    exc = excerto(item.get("url") or "")
    if exc:
        item["conteudo"] = exc
    return item
