"""Base dos conectores: HTTP com timeout + normalização.

Todo coletor devolve dicts neste formato:
  url, titulo, resumo, trecho, tipo, data_pub, data_evento,
  pais, lingua, payload (dict com o resto do metadado bruto)
"""
import hashlib
import json
import re
import urllib.parse
import urllib.request

UA = ("DatacenterPracinha/0.1 (+pesquisa; contato: dono)")


def http_get(url, timeout=20, headers=None):
    h = {"User-Agent": UA, "Accept": "application/json, text/html"}
    h.update(headers or {})
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def http_json(url, timeout=20, headers=None):
    return json.loads(http_get(url, timeout=timeout, headers=headers))


def url_hash(url):
    """Chave de dedup: ignora tracking e barra final."""
    u = (url or "").strip()
    u = u.split("#", 1)[0]
    u = re.sub(r"[?&](utm_[^=&]+|fbclid|gclid)=[^&]*", "", u)
    u = u.rstrip("/")
    return hashlib.sha256(u.encode("utf-8")).hexdigest()


def http_text(url, timeout=20):
    return http_get(url, timeout=timeout).decode("utf-8", "replace")


def data_de_iso(s):
    "'20260101T153000Z' -> '2026-01-01'"""
    m = re.match(r"(\d{4})(\d{2})(\d{2})", str(s or ""))
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)}" if m else ""
