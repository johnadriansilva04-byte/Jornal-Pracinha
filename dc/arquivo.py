"""Arquivo sob comando: o dono manda 'Arquivar' no Telegram e o
worker baixa a fonte na hora — HTML + metadados em storage/.
"""
import json
import re
import time
import urllib.request
from pathlib import Path

from . import config
from .coleta import base


def arquivar(descoberta):
    """Baixa a URL e guarda snapshot + metadados. Devolve o path."""
    did = descoberta["id"]
    pasta = config.STORAGE / f"doc-{did}"
    pasta.mkdir(parents=True, exist_ok=True)
    url = descoberta["url"]
    try:
        bruto = base.http_get(url, timeout=30)
        ct = "html"
        nome = "pagina.html"
        if b"%PDF" in bruto[:1024]:
            ct, nome = "pdf", "documento.pdf"
    except Exception as exc:
        return None, f"download falhou: {exc}"
    destino = pasta / nome
    destino.write_bytes(bruto)
    meta = {
        "id": did, "url": url, "titulo": descoberta.get("titulo"),
        "baixado_em": time.time(), "bytes": len(bruto),
        "tipo": ct,
    }
    (pasta / "meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2),
        encoding="utf-8")
    return str(pasta), "ok"
