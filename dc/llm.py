"""Chamada de LLM do datacenter com pool de provedores (OpenAI-compat).

Ordem: o principal (LLM_BASE_URL/API_KEY/MODEL ou Workers AI do CF)
depois as reservas de LLM_POOL (JSON no .env). Quando um provedor
dá 429/5xx/timeout, a chamada cai pro próximo da fila na hora —
429 não é mais motivo pra síntese dormir.

Sem nenhum provedor configurado, nada acontece: quem chama decide
o fallback.
"""
import json
import re
import urllib.request
import urllib.error

from . import config

# índice do provedor que respondeu por último: a próxima chamada
# começa por ele (quem tá vivo tende a continuar vivo).
_PREF = [0]


def _provedores():
    """[(url, key, model)] na ordem de tentativa."""
    principal = None
    if config.LLM_BASE_URL and config.LLM_API_KEY:
        principal = (config.LLM_BASE_URL, config.LLM_API_KEY,
                     config.LLM_MODEL or "default")
    pool = []
    for p in getattr(config, "LLM_POOL", []) or []:
        url = (p.get("url") or "").strip().rstrip("/")
        key = (p.get("key") or "").strip()
        model = (p.get("model") or "default").strip()
        if url and key:
            pool.append((url, key, model))
    # Pool primeiro quando o "principal" e' so o fallback do Workers
    # AI (conta compartilhada com o bot, estoura 429); principal
    # explicito no env continua na frente.
    if getattr(config, "LLM_PRINCIPAL_E_CF", False) and pool:
        lista = pool + ([principal] if principal else [])
    else:
        lista = ([principal] if principal else []) + pool
    # dedup por url, preservando ordem
    # dedup por (url, chave): mesma API com chave diferente e
    # provedor novo — cada chave tem cota propria.
    vistos, saida = set(), []
    for item in lista:
        if (item[0], item[1]) not in vistos:
            vistos.add((item[0], item[1]))
            saida.append(item)
    return saida


def configurado():
    return bool(_provedores())


def _chamar(url, key, model, prompt, max_tokens, timeout):
    corpo = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.2,
        "max_tokens": max_tokens,
    }).encode()
    req = urllib.request.Request(
        url.rstrip("/") + "/chat/completions",
        data=corpo,
        headers={"Content-Type": "application/json",
                 "User-Agent": "Mozilla/5.0",
                 "Authorization": "Bearer " + key})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        resp = json.loads(r.read().decode())
    return (resp["choices"][0]["message"]["content"] or "")


def texto(prompt, max_tokens=600, timeout=90):
    """Devolve o texto cru da resposta. Tenta cada provedor do pool
    em ordem a partir do último que funcionou; o último erro é
    levantado só quando TODOS falham."""
    provedores = _provedores()
    if not provedores:
        raise RuntimeError("LLM não configurado")
    inicio = _PREF[0] % len(provedores)
    ordem = provedores[inicio:] + provedores[:inicio]
    ultimo = None
    for i, (url, key, model) in enumerate(ordem):
        try:
            saida = _chamar(url, key, model, prompt, max_tokens, timeout)
            _PREF[0] = (inicio + i) % len(provedores)
            return saida
        except Exception as exc:
            ultimo = exc
            print(f"[llm] {url} falhou ({type(exc).__name__} "
                  f"{str(exc)[:80]}), próximo da fila", flush=True)
    raise ultimo


def json_resposta(prompt, max_tokens=600, timeout=90):
    """Devolve o primeiro objeto JSON da resposta."""
    bruto = texto(prompt, max_tokens, timeout)
    m = re.search(r"\{.*\}", bruto, re.S)
    return json.loads(m.group(0)) if m else {}
