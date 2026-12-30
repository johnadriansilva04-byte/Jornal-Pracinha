"""Embeddings semânticos via Workers AI (bge-m3, multilíngue).

O casamento descoberta↔parágrafo deixa de ser por palavra e
passa a ser por SIGNIFICADO: "exclusão documental" encontra
"invisibilidade civil" mesmo sem termo em comum. O caso Barbacena
aparece porque o documento fala da mesma coisa que a tese —
ninguém precisa ter digitado o nome.

Cache por hash do texto numa tabela `emb` — parágrafo e
descoberta são embedados uma vez só. Sem credencial CF ou com
falha do modelo, degrada pro FTS quietamente.
"""
import hashlib
import json
import math
import struct
import time
import urllib.request

from . import config

MODEL = "@cf/baai/bge-m3"   # multilíngue, cobre português
_MODELO_OK = {"v": None}


def _disponivel():
    if _MODELO_OK["v"] is False:
        return False
    return bool(config.LLM_BASE_URL and config.LLM_API_KEY)


def _post(payload, timeout=60):
    req = urllib.request.Request(
        config.LLM_BASE_URL.rstrip("/") + "/embeddings",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": "Bearer " + config.LLM_API_KEY,
            "Content-Type": "application/json",
        },
        method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _embed_lote(textos):
    global _MODELO_OK
    try:
        resp = _post({"model": MODEL, "input": textos})
        dados = resp.get("data") or []
        if len(dados) != len(textos):
            _MODELO_OK["v"] = False
            return None
        return [d["embedding"] for d in dados]
    except Exception:
        _MODELO_OK["v"] = False
        return None


def _hash(texto):
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()[:32]


def _pack(v):
    return struct.pack(f"<{len(v)}f", *v)


def _unpack(b):
    n = len(b) // 4
    return list(struct.unpack(f"<{n}f", b))


def garantir_tabela(con):
    con.execute(
        "CREATE TABLE IF NOT EXISTS emb("
        "hash TEXT PRIMARY KEY, vec BLOB NOT NULL)")
    con.commit()


def _vetor(con, texto):
    garantir_tabela(con)
    h = _hash(texto)
    row = con.execute("SELECT vec FROM emb WHERE hash=?",
                      (h,)).fetchone()
    if row:
        return _unpack(row["vec"])
    outs = _embed_lote([texto[:2000]])
    if not outs:
        return None
    con.execute("INSERT OR REPLACE INTO emb(hash,vec) "
                "VALUES(?,?)", (h, _pack(outs[0])))
    con.commit()
    return outs[0]


def _cos(a, b):
    dot = na = nb = 0.0
    for x, y in zip(a, b):
        dot += x * y
        na += x * x
        nb += y * y
    if na == 0 or nb == 0:
        return 0.0
    return dot / (math.sqrt(na) * math.sqrt(nb))


def _garante_paragrafos(con):
    """Embeda todo parágrafo ainda sem vetor (uma vez cada,
    em lotes — a primeira rodada é a cara, depois é cache)."""
    rows = con.execute(
        "SELECT id, texto FROM paragrafos").fetchall()
    faltando = []
    for r in rows:
        h = _hash(r["texto"])
        tem = con.execute(
            "SELECT 1 FROM emb WHERE hash=?", (h,)).fetchone()
        if not tem:
            faltando.append((h, r["texto"]))
    for i in range(0, len(faltando), 50):
        lote = faltando[i:i + 50]
        outs = _embed_lote([t[:2000] for _, t in lote])
        if not outs:
            return False
        for (h, _), v in zip(lote, outs):
            con.execute("INSERT OR REPLACE INTO emb(hash,vec) "
                        "VALUES(?,?)", (h, _pack(v)))
        con.commit()
        time.sleep(0.3)
    return True


def similares_paragrafos(con, texto_item, k=6):
    """Top-k parágrafos por cosseno com o item → [(id, score)]."""
    if not _disponivel():
        return []
    garantir_tabela(con)
    if not _garante_paragrafos(con):
        return []
    q = _vetor(con, texto_item)
    if not q:
        return []
    rows = con.execute("SELECT id, texto FROM paragrafos").fetchall()
    scores = []
    for r in rows:
        row = con.execute("SELECT vec FROM emb WHERE hash=?",
                          (_hash(r["texto"]),)).fetchone()
        if row:
            scores.append((_cos(q, _unpack(row["vec"])), r["id"]))
    scores.sort(reverse=True)
    return scores[:k]


def score_maximo(con, texto_item):
    """Similaridade máxima com qualquer parágrafo — sinal
    semântico pro pré-filtro do funil."""
    sims = similares_paragrafos(con, texto_item, k=1)
    return sims[0][1] if sims else None
