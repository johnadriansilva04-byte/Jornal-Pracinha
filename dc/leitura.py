"""Leitura barata: baixa e extrai o texto ANTES de perguntar.

Sem LLM, sem token, sem dependência. HTML vira texto por regex;
PDF fica como bytes (a stdlib não tem parser) e o título segue
respondendo por ele. O texto extraído é o que o agente pontua —
o motor para de julgar pelo título.

Baixa para storage/tmp-<id>/ e não para o acervo: se o doutor
descartar, apaga; se arquivar, o mesmo arquivo é promovido sem
baixar de novo; se rascunhar, some o corpo e fica a ficha.
"""
import html
import re
import urllib.request

from . import config
from .coleta import base

_SCRIPT = re.compile(
    r"<(script|style|noscript|svg|iframe|form)[^>]*>.*?</\1>",
    re.I | re.S)
_COMENTARIO = re.compile(r"<!--.*?-->", re.S)
_BLOCO = re.compile(r"</?(p|div|br|li|h[1-6]|tr|section|article)\b[^>]*>",
                    re.I)
_TAG = re.compile(r"<[^>]+>")
_ESPACO = re.compile(r"[ \t\r\f\v]+")
_LINHAS = re.compile(r"\n{3,}")


def texto_de_html(bruto):
    """HTML cru -> texto legível, sem navegação nem script."""
    if isinstance(bruto, bytes):
        bruto = bruto.decode("utf-8", "ignore")
    t = _COMENTARIO.sub(" ", bruto)
    t = _SCRIPT.sub(" ", t)
    t = _BLOCO.sub("\n", t)
    t = _TAG.sub(" ", t)
    t = html.unescape(t)
    t = _ESPACO.sub(" ", t)
    t = "\n".join(linha.strip() for linha in t.split("\n"))
    return _LINHAS.sub("\n\n", t).strip()


def pasta_tmp(descoberta_id):
    pasta = config.STORAGE / f"tmp-{descoberta_id}"
    pasta.mkdir(parents=True, exist_ok=True)
    return pasta


def ler(descoberta):
    """Baixa e extrai. Devolve (texto, caminho, motivo).

    texto vazio + motivo preenchido = não deu pra ler (paywall,
    PDF, página só de JS). O chamador decide o que fazer.
    """
    did = descoberta["id"]
    url = descoberta.get("url") or ""
    if not url:
        return "", "", "sem url"
    try:
        bruto = base.http_get(url, timeout=30)
    except Exception as exc:
        return "", "", "download falhou: " + str(exc)[:120]

    pasta = pasta_tmp(did)
    if b"%PDF" in bruto[:1024]:
        destino = pasta / "documento.pdf"
        destino.write_bytes(bruto)
        texto = _texto_pdf(destino)
        if texto:
            return texto, str(destino), ""
        return "", str(destino), ("pdf sem camada de texto "
                                  "(escaneado: precisa OCR)")

    destino = pasta / "pagina.html"
    destino.write_bytes(bruto)
    texto = texto_de_html(bruto)
    if len(texto) < config.LEITURA_MIN_CHARS:
        return "", str(destino), (f"texto curto ({len(texto)} chars): "
                                  "paywall ou página só de script")
    return texto, str(destino), ""


def promover(tmp_path, descoberta_id):
    """Move o que já foi baixado pro acervo definitivo."""
    import json
    import shutil
    import time

    origem = config.STORAGE / str(tmp_path) if tmp_path else None
    if not origem or not origem.exists():
        return None
    pasta = config.STORAGE / f"doc-{descoberta_id}"
    pasta.mkdir(parents=True, exist_ok=True)
    for arq in origem.iterdir():
        shutil.move(str(arq), str(pasta / arq.name))
    try:
        origem.rmdir()
    except OSError:
        pass
    meta = {"id": descoberta_id, "promovido_em": time.time(),
            "origem": "leitura previa"}
    (pasta / "meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2),
        encoding="utf-8")
    return str(pasta)


def apagar(tmp_path):
    """Descarta o corpo baixado (descartar/rascunhar)."""
    import shutil

    if not tmp_path:
        return
    pasta = config.STORAGE / str(tmp_path)
    if pasta.name.startswith("tmp-"):
        shutil.rmtree(pasta, ignore_errors=True)


def _texto_pdf(caminho, max_paginas=15):
    """Extrai a camada de texto do PDF com pypdf — zero token.
    PDF escaneado (sem texto) devolve vazio e o chamador marca
    sem_leitura; OCR de verdade precisaria de tesseract."""
    try:
        from pypdf import PdfReader
    except ImportError:
        return ""
    try:
        leitor = PdfReader(str(caminho))
        partes = []
        for i, pagina in enumerate(leitor.pages[:max_paginas]):
            try:
                partes.append(pagina.extract_text() or "")
            except Exception:
                continue
        texto = "\n\n".join(p for p in partes if p).strip()
        return texto
    except Exception:
        return ""


def enriquecer(descoberta):
    """Preenche 'conteudo' pro sintetizador: usa o texto que o
    funil já leu (descobertas.texto) ou baixa agora pelo mesmo
    caminho — sem token, só extração local."""
    if descoberta.get("conteudo") or descoberta.get("texto"):
        return
    texto, _caminho, _motivo = ler({
        "id" : descoberta.get("id") or 0,
        "url": descoberta.get("url") or ""})
    if texto:
        descoberta["conteudo"] = texto
