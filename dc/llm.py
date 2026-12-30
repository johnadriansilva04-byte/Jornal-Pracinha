"""Chamada única de LLM do datacenter (API compatível com OpenAI).

Centraliza URL, chave, modelo e parsing de JSON — o agente e o
vocabulário usam o mesmo caminho. Sem chave configurada, nada
acontece: quem chama decide o fallback.
"""
import json
import re
import urllib.request

from . import config


def configurado():
    return bool(config.LLM_BASE_URL and config.LLM_API_KEY)


def texto(prompt, max_tokens=600, timeout=90):
    """Devolve o texto cru da resposta. Levanta exceção se falhar."""
    if not configurado():
        raise RuntimeError("LLM não configurado")
    corpo = json.dumps({
        "model": config.LLM_MODEL or "default",
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.2,
        "max_tokens": max_tokens,
    }).encode()
    req = urllib.request.Request(
        config.LLM_BASE_URL.rstrip("/") + "/chat/completions",
        data=corpo,
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + config.LLM_API_KEY})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        resp = json.loads(r.read().decode())
    return (resp["choices"][0]["message"]["content"] or "")


def json_resposta(prompt, max_tokens=600, timeout=90):
    """Devolve o primeiro objeto JSON da resposta."""
    bruto = texto(prompt, max_tokens, timeout)
    m = re.search(r"\{.*\}", bruto, re.S)
    return json.loads(m.group(0)) if m else {}
