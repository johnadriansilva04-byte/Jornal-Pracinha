"""Vocabulário de busca LIDO dos artigos do doutor.

O motor não busca por palavra que alguém digitou: ele abre os
artigos, lê o que o autor declarou (palavras-chave dos resumos,
em português e inglês), o que ele nomeou (títulos de seção) e os
nomes próprios que ele cita. É isso que vira consulta nos
acervos. Barbacena entra na busca porque está escrita na tese.

Nada de TF-IDF sobre o corpo do texto: a sopa de frequência só
produzia fragmento de URL ("zenodo records files") e muleta de
linguagem ("pode ser"). Palavra-chave declarada, título de seção
e nome próprio são sinal limpo — e continuam sendo leitura da
tese, não lista digitada por ninguém.
"""
import hashlib
import json
import re
import time

from . import config, db, llm

CHAVE_META = "vocabulario_tese"

# "**Palavras-chave:** a; b; c." / "**Keywords:** a; b; c."
_CHAVE = re.compile(
    r"^[ \t>*_#-]*(palavras[- ]chave|keywords)[ \t>*_]*:[ \t]*(.+)$",
    re.I | re.M)
_TITULO = re.compile(r"^#[ \t]+(.+)$", re.M)
_SECAO = re.compile(r"^#{2,3}[ \t]+(.+)$", re.M)
_NUMERO = re.compile(r"^\s*\d+(?:\.\d+)*[.)]?\s*")

# seção que todo artigo tem: não diz nada sobre o tema
_SECAO_GENERICA = re.compile(
    r"^(introdu|metodolog|m[eé]todo|resultado|discuss|conclus|"
    r"considera|refer[eê]ncia|bibliografia|agradecimento|normas|"
    r"limites|agenda|resumo|abstract)", re.I)

MAX_POR_LISTA = 24


def _sem_marcacao(texto):
    t = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", texto or "")
    t = re.sub(r"https?://\S+", " ", t)
    return re.sub(r"[*_`#>|]", " ", t)


_ARTIGO = re.compile(r"^(o|a|os|as|um|uma|da|do|das|dos|de)\s+", re.I)


def _limpa_termo(termo):
    termo = _NUMERO.sub("", termo).strip(" .;:,—-")
    termo = _ARTIGO.sub("", termo)
    termo = re.sub(r"\s+", " ", termo)
    if len(termo) < 4 or len(termo) > 70:
        return ""
    if termo.lower() in ("brasil", "resumo", "abstract"):
        return ""
    return termo


def _lista_chaves(bruto):
    partes = re.split(r"[;,]|\s+e\s+", bruto)
    return [t for t in (_limpa_termo(p) for p in partes) if t]


def minerar(texto_md):
    """Markdown do artigo -> vocabulário declarado pelo autor.

    Devolve {"titulo", "palavras_chave_pt", "palavras_chave_en",
    "secoes"}. Função pura: serve pra testar sem banco.
    """
    texto = _sem_marcacao(texto_md)
    titulo = ""
    m = _TITULO.search(texto_md)
    if m:
        titulo = _limpa_termo(m.group(1))

    pt, en = [], []
    for rotulo, valor in _CHAVE.findall(texto):
        destino = en if rotulo.lower().startswith("keyword") else pt
        destino.extend(_lista_chaves(valor))

    secoes = []
    # títulos lidos do markdown original: _sem_marcacao come o '#'
    for bruto in _SECAO.findall(texto_md):
        secao = _limpa_termo(bruto)
        if not secao or _SECAO_GENERICA.match(secao):
            continue
        # "O filtro invisível: a gestão populacional" -> guarda o
        # trecho mais específico, que é o que nomeia o conceito
        partes = [_limpa_termo(p) for p in re.split(r"[—:]", secao)]
        secoes.extend(p for p in partes if len(p) > 8)
    return {"titulo": titulo, "palavras_chave_pt": pt,
            "palavras_chave_en": en, "secoes": secoes}


def _unico(listas, limite=MAX_POR_LISTA):
    vistos, saida = set(), []
    for lista in listas:
        for termo in lista:
            chave = termo.strip().lower()
            if not chave or chave in vistos:
                continue
            vistos.add(chave)
            saida.append(termo.strip())
    return saida[:limite]


PROMPT = (
    "Você indexa a pesquisa de um doutor. Leia o artigo abaixo e "
    "devolva SOMENTE JSON, sem comentário:\n"
    '{"casos": ["nomes próprios concretos que aparecem no texto: '
    'instituição, lugar, pessoa, lei, processo"], '
    '"conceitos": ["expressões de 2 a 4 palavras que nomeiam o '
    'mecanismo ou o conceito operacional do artigo"], '
    '"limites": ["o que o próprio artigo admite como limite ou '
    'refutação possível"]}\n'
    "Regras: caso é nome que existiria numa busca (Barbacena, "
    "Defensoria Pública da União); conceito é ferramenta de análise "
    "(filtro de fracionamento, cidadania regulada); NÃO invente — só "
    "o que está escrito; nada de seção genérica (introdução, "
    "conclusão, resultados); no máximo 8 de cada.\n\nTÍTULO: ")


def _hash(texto):
    return hashlib.sha1(texto.encode("utf-8")).hexdigest()[:16]


def _cache_ler(con, chave):
    row = con.execute("SELECT valor FROM meta WHERE chave=?",
                      ("vocab_llm:" + chave,)).fetchone()
    if not row:
        return None
    try:
        return json.loads(row["valor"])
    except Exception:
        return None


def _cache_gravar(con, chave, valor):
    con.execute(
        "INSERT INTO meta(chave,valor) VALUES(?,?) "
        "ON CONFLICT(chave) DO UPDATE SET valor=excluded.valor",
        ("vocab_llm:" + chave, json.dumps(valor, ensure_ascii=False)))
    con.commit()


def minerar_llm(texto_md, titulo=""):
    """Caso, conceito e limite lidos por LLM. None se não houver LLM.

    Manda título, palavras-chave, seções e o começo do corpo: é o
    suficiente pra nomear caso e conceito sem pagar o artigo inteiro.
    """
    if not llm.configurado():
        return None
    v = minerar(texto_md)
    corpo = _sem_marcacao(texto_md)
    recorte = corpo[:12000]
    prompt = (PROMPT + (titulo or v["titulo"] or "(sem título)")
              + "\nPALAVRAS-CHAVE: "
              + "; ".join(v["palavras_chave_pt"]
                          + v["palavras_chave_en"])
              + "\nSEÇÕES: " + "; ".join(v["secoes"][:15])
              + "\n\nARTIGO:\n" + recorte)
    dados = llm.json_resposta(prompt, max_tokens=700)
    if not isinstance(dados, dict):
        return None
    return {"casos": [str(x).strip() for x in (dados.get("casos") or [])
                      if str(x).strip()][:8],
            "conceitos": [str(x).strip()
                          for x in (dados.get("conceitos") or [])
                          if str(x).strip()][:8],
            "limites": [str(x).strip()
                        for x in (dados.get("limites") or [])
                        if str(x).strip()][:5]}


def _llm_do_artigo(con, texto, titulo):
    """Cache por conteúdo: artigo não editado não custa token.
    Falha também cacheia (6h) — senão cada ciclo martela a API
    com 429 quando o modelo está fora."""
    chave = _hash((config.LLM_MODEL or "") + "\n" + texto)
    guardado = _cache_ler(con, chave)
    if isinstance(guardado, dict) and "_falha_ate" in guardado:
        if guardado["_falha_ate"] > time.time():
            return None
    elif guardado is not None:
        return guardado
    try:
        dados = minerar_llm(texto, titulo)
    except Exception as exc:
        print("[vocabulario] LLM falhou: " + str(exc), flush=True)
        dados = None
    if dados is None:
        _cache_gravar(con, chave,
                      {"_falha_ate": time.time() + 6 * 3600})
        return None
    _cache_gravar(con, chave, dados)
    return dados


def atualizar(con):
    """Lê os artigos do acervo e grava o vocabulário em meta.

    Chamado no boot e a cada ciclo: se o doutor editar um artigo,
    o vocabulário acompanha sem ninguém reconfigurar nada. Com LLM
    configurado, caso/conceito/limite vêm de leitura; sem ele, das
    palavras-chave e dos títulos de seção (mais ruidoso, mas local).
    """
    from . import entidades

    pt, en, secoes = [], [], []
    casos, conceitos, limites = [], [], []
    houve_llm = False
    for obra in db.obras(con):
        caminho = obra.get("caminho") or ""
        if not caminho.lower().endswith(".md"):
            continue
        try:
            texto = (config.BASE / caminho).read_text(encoding="utf-8")
        except OSError:
            continue
        v = minerar(texto)
        pt.extend(v["palavras_chave_pt"])
        en.extend(v["palavras_chave_en"])
        secoes.extend(v["secoes"])
        lido = _llm_do_artigo(con, texto, v["titulo"] or obra["titulo"])
        if lido:
            houve_llm = True
            casos.extend(lido["casos"])
            conceitos.extend(lido["conceitos"])
            limites.extend(lido["limites"])

    nomes = entidades.atualizar(con)
    # com LLM, seção genérica ("civil e penal") sai do vocabulário:
    # conceito lido vale mais que título de seção
    base_pt = _unico([pt, conceitos])
    dados = {"pt": _unico([base_pt, [] if houve_llm else secoes]),
             "en": _unico([en]),
             "secoes": _unico([secoes]),
             "casos": _unico([casos], 24),
             "limites": _unico([limites], 12),
             "nomes": _unico([casos, nomes], 96)}
    con.execute(
        "INSERT INTO meta(chave,valor) VALUES(?,?) "
        "ON CONFLICT(chave) DO UPDATE SET valor=excluded.valor",
        (CHAVE_META, json.dumps(dados, ensure_ascii=False)))
    con.commit()
    return dados


def atuais(con):
    """Vocabulário em vigor (lido do meta, barato de consultar)."""
    row = con.execute("SELECT valor FROM meta WHERE chave=?",
                      (CHAVE_META,)).fetchone()
    try:
        dados = json.loads(row["valor"]) if row else {}
    except Exception:
        dados = {}
    return {"pt": dados.get("pt") or [],
            "en": dados.get("en") or [],
            "secoes": dados.get("secoes") or [],
            "casos": dados.get("casos") or [],
            "limites": dados.get("limites") or [],
            "nomes": dados.get("nomes") or []}


def termos(con, n=8):
    """Termos da tese pra consulta (português, na ordem declarada)."""
    v = atuais(con)
    return _unico([v["pt"], v["secoes"], v["nomes"]], n)


def limites(con, n=6):
    """O que a própria tese admite como limite — ângulo de
    refutação que o agente pode procurar na descoberta."""
    return _unico([atuais(con)["limites"]], n)


def termos_en(con, n=8):
    """Termos que o próprio autor declarou em inglês."""
    return _unico([atuais(con)["en"]], n)


def _rotacionar(lista, n, volta):
    """Fatia cíclica: o acervo de nomes é maior que a cota de
    consulta, então cada ciclo busca um pedaço diferente. Nome do
    pé da lista (Barbacena) entra na busca, só não sempre na
    mesma rodada."""
    if not lista:
        return []
    if len(lista) <= n:
        return lista[:n]
    inicio = (volta * n) % len(lista)
    return [lista[(inicio + i) % len(lista)] for i in range(n)]


def nomes(con, n=8, volta=0):
    """Nomes próprios citados na tese (Barbacena, FEB...).

    Caso nomeado pelo LLM é caso de verdade: entra sempre. O resto
    do acervo roda em fatias, porque é maior que a cota."""
    v = atuais(con)
    casos = v["casos"][:max(1, n // 2)]
    resto = [x for x in v["nomes"] if x not in casos]
    return _unico([casos, _rotacionar(resto, n - len(casos), volta)], n)


def consulta(con, n=8, nomes_proprios=False, volta=0):
    """Consulta estilo GDELT/OpenAlex: OR de termos entre aspas."""
    lista = (nomes(con, n, volta) if nomes_proprios
             else termos(con, n))
    if not lista:
        # acervo ainda não lido (primeiro boot): estreia com o seed
        lista = list(config.TESE_INICIAL["conceitos"][:5])
        print("[vocabulario] acervo ainda não lido: consulta de "
              "estreia", flush=True)
    return "(" + " OR ".join(f'"{t}"' if " " in t else t
                             for t in lista) + ")"
