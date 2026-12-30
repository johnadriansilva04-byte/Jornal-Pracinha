"""Agente de relevância: decide se a descoberta merece acordar o dono
e escreve o porquê em linguagem falada — o Telegram tem que soar
como o Pracinha falando, não como telemetria.

Duas vias: LLM (se configurado) ou heurística por conceitos da
tese. O LLM recebe os artigos do doutor e conecta cada descoberta
aos argumentos DELE — citando artigo e seção quando faz sentido.
O agente procura evidência CONTRA a tese também.
"""
import json
import re
import urllib.request

from . import config, db

PESO_CRED = {"oficial": 25, "científico": 20, "acervo": 15,
             "jornalismo": 10}


def _norm(texto):
    """Minúsculas sem acento — 'eugênia' casa com 'eugenia'."""
    import unicodedata
    t = unicodedata.normalize("NFKD", str(texto or "").lower())
    return "".join(c for c in t if not unicodedata.combining(c))


def _tokens(texto):
    return set(re.findall(r"[a-z]{4,}", _norm(texto)))


def _fala(item, con, frases, comum):
    """A frase que o dono lê: o que é + por que importa + o que dá
    pra argumentar. Na heurística, amarra na obra mais próxima."""
    tese = db.tese_ativa(con) or {}
    titulo_tese = tese.get("titulo") or "a tese"
    if frases:
        lista = ", ".join(f'"{f}"' for f in frases[:3])
        obra = _obra_mais_proxima(item, con)
        alvo = (f" no artigo \"{obra['titulo'][:60]}\""
                if obra else f" dentro de {titulo_tese}")
        return (f"Fala de {lista} — sustenta o que o senhor "
                f"argumenta{alvo}.")
    if comum:
        return ("Toca de leve nos conceitos da tese — vale uma "
                "olhada antes de arquivar.")
    return ""


def _obra_mais_proxima(item, con):
    """A obra do doutor com mais sobreposição de conceitos."""
    corpo = _norm(" ".join(str(item.get(k) or "")
                           for k in ("titulo", "resumo", "trecho")))
    melhor, melhor_n = None, 0
    for o in db.obras(con):
        conceitos = json.loads(o["conceitos"] or "[]")
        n = sum(1 for c in conceitos
                if len(_norm(c)) >= 5 and _norm(c) in corpo)
        if n > melhor_n:
            melhor, melhor_n = o, n
    return melhor


def _heuristica(item, con):
    """Score 0-100: tokens soltos contam pouco; FRASE de conceito
    inteira no texto é o que separa achado real de ruído de portal."""
    tese = db.tese_ativa(con)
    if not tese:
        return 0, "", "contexto"
    conceitos = [c for c in (db.conceitos_tese(con) +
                             [tese["titulo"], tese["enunciado"]])
                 if c and len(c) >= 4]
    alvo = _tokens(" ".join(conceitos))
    corpo = " ".join(str(item.get(k) or "")
                     for k in ("titulo", "resumo", "trecho"))
    texto = _tokens(corpo)
    if not alvo or not texto:
        return 0, "", "contexto"
    comum = alvo & texto
    corpo_n = _norm(corpo)
    frases = [c for c in conceitos
              if len(_norm(c)) >= 5 and _norm(c) in corpo_n]
    score = min(45, len(comum) * 12)
    score += min(40, 20 * len(frases))
    score += int(PESO_CRED.get(item.get("credibilidade")
                               or "jornalismo", 10) * 0.6)
    fala = _fala(item, con, frases, comum)
    return score, fala, "contexto"


def _llm(item, con):
    """Chama o LLM configurado; devolve (score, fala, tipo) ou None."""
    if not (config.LLM_BASE_URL and config.LLM_API_KEY):
        return None
    tese = db.tese_ativa(con) or {}
    conceitos = ", ".join(db.conceitos_tese(con)[:12])
    obras = db.obra_resumo_prompt(con)
    try:
        from . import vocabulario
        limites = vocabulario.limites(con)
    except Exception:
        limites = []
    prompt = (
        "Você é o agente de relevância de uma pesquisa. A tese do "
        "dono é: \"" + tese.get("enunciado", "") + "\" (linha: "
        + tese.get("titulo", "") + "). Conceitos: " + conceitos
        + ".\n\nARTIGOS QUE O DOUTOR JÁ ESCREVEU — use pra conectar "
        "a descoberta aos argumentos DELE, citando artigo e seção "
        "quando fizer sentido:\n" + obras
        + ("\n\nLIMITES QUE A PRÓPRIA TESE ADMITE (procure "
           "descoberta que os confirme ou os derrube): "
           + "; ".join(limites) if limites else "")
        + "\n\nAvalie a "
        "descoberta e responda SOMENTE JSON: {\"score\": 0-100, "
        "\"fala\": \"1-2 frases em pt-BR FALADO, como quem conta "
        "pro doutor o que achou — diga EXPLICITAMENTE qual "
        "argumento do artigo dele a descoberta sustenta, contradiz "
        "ou complementa\", \"artigo\": \"título citado ou vazio\", "
        "\"secao\": \"seção citada ou vazio\", \"tipo\": "
        "\"favor\"|\"contra\"|\"contexto\"}. Seja rigoroso: 80+ só "
        "com evidência documental forte; procure o que CONTRADIZ a "
        "tese.\n\nTÍTULO: " + str(item.get("titulo")) + "\nRESUMO: "
        + str(item.get("resumo")) + "\nTRECHO: "
        + str(item.get("trecho")) + "\nFONTE: "
        + str(item.get("fonte_nome")) + " ("
        + str(item.get("credibilidade")) + ")")
    corpo = json.dumps({
        "model": config.LLM_MODEL or "default",
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.3,
        "max_tokens": 400,
    }).encode()
    req = urllib.request.Request(
        config.LLM_BASE_URL.rstrip("/") + "/chat/completions",
        data=corpo,
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + config.LLM_API_KEY})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            resp = json.loads(r.read().decode())
        txt = (resp["choices"][0]["message"]["content"] or "")
        m = re.search(r"\{.*\}", txt, re.S)
        dados = json.loads(m.group(0)) if m else {}
        fala = str(dados.get("fala") or dados.get("relevancia") or "")
        art = str(dados.get("artigo") or "").strip()
        sec = str(dados.get("secao") or "").strip()
        if art and art.lower() not in fala.lower():
            fala += " (artigo: " + art + (", seção: " + sec + ")"
                     if sec else ")")
        return (int(dados.get("score") or 0), fala,
                str(dados.get("tipo") or "contexto"))
    except Exception as exc:
        print("[agente] LLM falhou, caindo na heurística: " + str(exc),
              flush=True)
        return None


def avaliar(item, con):
    """Devolve (score, fala, tipo_evidencia).

    No modo acúmulo o LLM NÃO roda por item — ele é do
    sintetizador, que lê o acervo em lote na fase 2. Aqui só a
    heurística grátis ordena o que entra no banco.
    """
    if not config.ACUMULO:
        r = _llm(item, con)
        if r:
            return r
    return _heuristica(item, con)
