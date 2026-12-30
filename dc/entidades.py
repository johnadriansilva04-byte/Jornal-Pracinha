"""Entidades da TESE: o motor lê os artigos e extrai sozinho
os nomes próprios que deve procurar — casos, instituições,
pessoas, lugares. Barbacena entra aqui porque está CITADA
na tese, não porque alguém digitou.

Sem LLM: regex sobre os parágrafos snapshot. Roda uma vez
por ciclo e alimenta o vocabulário de busca, então todo
coletor passa a buscar as entidades descobertas.
"""
import json
import re
import unicodedata

_STOP = {
    "the", "and", "for", "with", "from", "that", "this", "are",
    "was", "were", "has", "have", "not", "but", "you", "your",
    "a", "o", "as", "os", "um", "uma",
    "de", "da", "do", "das", "dos", "e", "em", "no", "na",
    "para", "por", "com", "uma", "que", "seu", "sua",
    "ele", "ela", "se", "ao", "aos", "às", "ou", "como",
    "mais", "menos", "muito", "pouco", "todo", "toda",
    "brasil", "brasileiro", "brasileira", "estado", "governo",
    "direito", "direitos", "lei", "leis", "artigo", "artigos",
    "figura", "figuras", "tabela", "capítulo", "capitulo",
}

# palavra capitalizada que abre frase, não nomeia nada
_NAO_NOME = {
    "convem", "resta", "antes", "depois", "disponivel", "assim",
    "contudo", "porem", "todavia", "nesse", "nesta", "neste",
    "este", "esta", "esse", "essa", "aqui", "alem", "quando",
    "embora", "caso", "dado", "feito", "note", "veja", "segue",
    "trata", "cumpre", "importa", "urge", "logo", "hoje",
    "ontem", "sempre", "nunca", "talvez", "tal", "qual", "quem",
    "onde", "como", "sobre", "para", "pelo", "pela", "nos",
    "nas", "tambem", "entao", "enfim", "alias", "ora", "eis",
    "segundo", "conforme", "durante", "apos", "ate", "entre",
}

# palavra que nomeia papel, não caso: sozinha não identifica nada
_PAPEL = {
    "pessoa", "processo", "publico", "publica", "penal", "federal",
    "uniao", "ministerio", "defensoria", "constituicao", "estado",
    "direito", "artigo", "tabela", "figura", "secao", "resumo",
    "introducao", "metodologia", "resultado", "discussao",
    "conclusao", "whatsapp", "zenodo", "orcid", "google",
    "preprint", "sumula", "acordao", "sentenca",
}


def _norm(texto):
    """Minúsculas sem acento — comparação estável de nomes."""
    t = unicodedata.normalize("NFKD", str(texto or "").lower())
    return "".join(c for c in t if not unicodedata.combining(c))


# sequência capitalizada: "Hospital Colônia de Barbacena"
_SEQ = re.compile(
    r"\b([A-ZÁÉÍÓÚÂÊÔÃÕÇ][\wáéíóúâêôãõçü-]*"
    r"(?:\s+(?:d[aeo]s?|e|[A-ZÁÉÍÓÚÂÊÔÃÕÇ][\wáéíóúâêôãõçü-]*)){1,4})")

# palavra capitalizada no MEIO da frase (não início de período)
_MEIO = re.compile(
    r"(?:^|(?<=[a-záéíóúâêôãõç,;]\s))"
    r"([A-ZÁÉÍÓÚÂÊÔÃÕÇ][\wáéíóúâêôãõçü-]{3,})")


def _limpa(nome):
    partes = re.split(r"\s+", nome.strip())
    # conectivo só sai das pontas: dentro do nome ele faz parte
    # ("Estatuto da Pessoa com Deficiência")
    while partes and _norm(partes[0]) in _STOP:
        partes.pop(0)
    while partes and _norm(partes[-1]) in _STOP:
        partes.pop()
    nome = " ".join(partes).strip(" ,.;:()")
    if len(nome) < 5 or len(nome) > 60:
        return ""
    if _norm(nome) in _STOP or nome.isdigit():
        return ""
    if all(_norm(p) in _STOP for p in partes):
        return ""
    return nome


def extrair_da_tese(con):
    """Minera os parágrafos dos artigos atrás de entidades.
    Devolve ranking [(nome, contagem)] — alimenta meta."""
    rows = con.execute("SELECT texto FROM paragrafos").fetchall()
    contagem = {}
    for r in rows:
        texto = r["texto"] or ""
        for m in _SEQ.finditer(texto):
            nome = _limpa(m.group(1))
            if nome:
                contagem[nome] = contagem.get(nome, 0) + 1
        for m in _MEIO.finditer(texto):
            nome = _limpa(m.group(1))
            if nome and " " not in nome:
                contagem[nome] = contagem.get(nome, 0) + 1
    return sorted(contagem.items(), key=lambda x: -x[1])


def _contagem_minuscula(con):
    """Quantas vezes cada palavra aparece em minúscula no meio da
    frase. Nome próprio quase nunca: é o que separa 'Barbacena'
    (4 capitalizadas, 0 minúsculas) de 'milhares' e 'sucessões'."""
    from collections import Counter
    contagem = Counter()
    padrao = re.compile(
        r"(?<=[a-záéíóúâêôãõç]\s)([a-záéíóúâêôãõç][\wáéíóúâêôãõçü-]{3,})")
    for r in con.execute("SELECT texto FROM paragrafos"):
        for m in padrao.finditer(r["texto"] or ""):
            contagem[_norm(m.group(1))] += 1
    return contagem


def nomes(con, limite=20, ranking=None):
    """Nomes próprios que a TESE cita, prontos pra virar busca.

    Nome composto vale mais que fragmento: 'Defensoria Pública da
    União' engole 'Defensoria', 'Pública' e 'União'. Palavra de
    papel (Pessoa, Processo, Penal) e palavra que abre frase
    (Convém, Resta) não identificam caso nenhum. Nome raro
    (Barbacena, citada 4 vezes) é caso; substantivo repetido cem
    vezes é tema, e tema já entra pelas palavras-chave.
    """
    if ranking is None:
        ranking = extrair_da_tese(con)
    multi = [(n, c) for n, c in ranking if " " in n]
    # sigla de duas letras no meio ("PR e Ponta Grossa") é recorte
    # de enumeração, não nome
    multi = [(n, c) for n, c in multi
             if c >= 2 and all(len(t) > 2 for t in n.split())
             and not n.isupper()]
    multi.sort(key=lambda x: (-len(x[0].split()), -x[1]))

    # pedaço de nome composto só é descartado quando o composto é
    # mais citado que a forma solta: 'Defensoria Pública da União'
    # (19x) engole 'Defensoria'; já 'Hospital Colônia de Barbacena'
    # (1x) não engole 'Barbacena' (4x) — o nome solto é a forma
    # principal e continua valendo como busca.
    composto = {}
    for n, c in multi:
        for w in n.split():
            chave = _norm(w)
            composto[chave] = max(composto.get(chave, 0), c)
    comuns = _contagem_minuscula(con)

    soltos = []
    for n, c in ranking:
        if " " in n or c > 12 or n.isupper() or "-" in n:
            continue
        chave = _norm(n)
        if chave in _PAPEL or chave in _NAO_NOME:
            continue
        if c < composto.get(chave, 0):
            continue
        # consistência de maiúscula: palavra que também aparece em
        # minúscula no texto é palavra comum, não nome
        total = c + comuns.get(chave, 0)
        if total and c / total < 0.8:
            continue
        soltos.append((n, c / total if total else 1.0, c))
    soltos.sort(key=lambda x: (-x[1], -x[2]))

    metade = limite // 2
    return ([n for n, _ in multi][:metade]
            + [n for n, _, _ in soltos][:limite - metade]
            + [n for n, _ in multi][metade:limite])[:limite]


def atualizar(con):
    """Grava em meta o ranking cru e os nomes já filtrados.
    Devolve os nomes filtrados (o que vira busca)."""
    ranking = extrair_da_tese(con)
    top = [n for n, c in ranking][:25]
    # guarda o acervo inteiro: a consulta roda sobre ele em fatias
    escolhidos = nomes(con, limite=60, ranking=ranking)
    for chave, valor in (("entidades_tese", top),
                         ("nomes_tese", escolhidos)):
        con.execute(
            "INSERT INTO meta(chave,valor) VALUES(?,?) "
            "ON CONFLICT(chave) DO UPDATE SET valor=excluded.valor",
            (chave, json.dumps(valor, ensure_ascii=False)))
    con.commit()
    return escolhidos


def nomes_salvos(con, n=12):
    """Nomes filtrados do último ciclo (leitura barata do meta)."""
    row = con.execute(
        "SELECT valor FROM meta WHERE chave='nomes_tese'").fetchone()
    try:
        lista = json.loads(row["valor"]) if row else []
    except Exception:
        lista = []
    return lista[:n]


def atuais(con, n=8):
    """Entidades descobertas na tese — os coletores buscam
    isso sem que ninguém tenha digitado."""
    row = con.execute(
        "SELECT valor FROM meta WHERE chave='entidades_tese'"
    ).fetchone()
    try:
        lista = json.loads(row["valor"]) if row else []
    except Exception:
        lista = []
    return lista[:n]
