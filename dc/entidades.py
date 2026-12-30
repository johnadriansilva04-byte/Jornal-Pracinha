"""Entidades da TESE: o motor lê os artigos e extrai sozinho
os nomes próprios que deve procurar — casos, instituições,
pessoas, lugares. Barbacena entra aqui porque está CITADA
na tese, não porque alguém digitou.

Sem LLM: regex sobre os parágrafos snapshot. Roda uma vez
por ciclo e alimenta `conceitos_tese`, então todo coletor
que usa conceitos passa a buscar as entidades descobertas.
"""
import re

_STOP = {
    "the", "and", "for", "with", "from", "that", "this", "are",
    "was", "were", "has", "have", "not", "but", "you", "your",
    "de", "da", "do", "das", "dos", "e", "em", "no", "na",
    "para", "por", "com", "uma", "um", "que", "seu", "sua",
    "ele", "ela", "se", "ao", "aos", "às", "ou", "como",
    "mais", "menos", "muito", "pouco", "todo", "toda",
    "brasil", "brasileiro", "brasileira", "estado", "governo",
    "direito", "direitos", "lei", "leis", "artigo", "artigos",
    "figura", "figuras", "tabela", "capítulo", "capitulo",
}

# sequência capitalizada: "Hospital Colônia de Barbacena"
_SEQ = re.compile(
    r"\b([A-ZÁÉÍÓÚÂÊÔÃÕÇ][\wáéíóúâêôãõçü-]*"
    r"(?:\s+(?:d[aeo]s?|e|[A-ZÁÉÍÓÚÂÊÔÃÕÇ][\wáéíóúâêôãõçü-]*)){1,4})")

# palavra capitalizada no MEIO da frase (não início de período)
_MEIO = re.compile(
    r"(?:^|(?<=[a-záéíóúâêôãõç,;]\s))"
    r"([A-ZÁÉÍÓÚÂÊÔÃÕÇ][\wáéíóúâêôãõçü-]{3,})")


def _limpa(nome):
    partes = [p for p in re.split(r"\s+", nome.strip())
              if p.lower() not in _STOP]
    nome = " ".join(partes).strip(" ,.;:()")
    if len(nome) < 5 or len(nome) > 60:
        return ""
    if nome.lower() in _STOP or nome.isdigit():
        return ""
    # rejeita sequência só de palavras de ligação
    if all(p.lower() in _STOP for p in partes):
        return ""
    return nome


def extrair_da_tese(con):
    """Minera os parágrafos dos artigos atrás de entidades.
    Devolve ranking [(nome, contagem)] — alimenta meta."""
    rows = con.execute(
        "SELECT texto FROM paragrafos").fetchall()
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
    ranking = sorted(contagem.items(), key=lambda x: -x[1])
    return ranking


def atualizar(con):
    """Roda a extração e grava top-25 em meta['entidades_tese']."""
    ranking = extrair_da_tese(con)
    top = [n for n, c in ranking if c >= 1][:25]
    import json
    con.execute(
        "INSERT INTO meta(chave,valor) VALUES('entidades_tese',?) "
        "ON CONFLICT(chave) DO UPDATE SET valor=excluded.valor",
        (json.dumps(top, ensure_ascii=False),))
    con.commit()
    return top


def atuais(con, n=8):
    """Entidades descobertas na tese — os coletores buscam
    isso sem que ninguém tenha digitado."""
    import json
    row = con.execute(
        "SELECT valor FROM meta WHERE chave='entidades_tese'"
    ).fetchone()
    try:
        lista = json.loads(row["valor"]) if row else []
    except Exception:
        lista = []
    return lista[:n]
