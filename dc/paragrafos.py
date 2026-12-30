"""Extrai os parágrafos dos artigos do doutor como snapshot.

Nunca toca no arquivo original: lê o .md, quebra em unidades
numeradas (secao.paragrafo) e grava no banco. É sobre esse
snapshot que o sintetizador monta o dossiê — se o artigo mudar,
roda sincronizar de novo e o histórico de provas fica intacto.
"""
import re

from . import config, db

MIN_CHARS = 60          # bloco menor que isso é ruído (citação, sigla)
MAX_CHARS = 4000        # parágrafo gigante vira um bloco só mesmo
PULAR_SECAO = re.compile(
    r"refer[eê]ncia|bibliografia|agradecimento", re.I)
PULAR_BLOCO = re.compile(
    r"palavras-chave|^\*\*[^*]{0,40}\*\*\s*$|orcid|preprint:", re.I)


def _secao_num(titulo, fallback):
    """'## 3. Metodologia' -> '3'; '## Introdução' -> 's2'."""
    m = re.match(r"\s*(\d+)", titulo or "")
    return m.group(1) if m else f"s{fallback}"


def extrair(texto_md):
    """Markdown -> lista de {numero, secao, texto}."""
    paragrafos = []
    secao_titulo = ""
    secao_num = "0"
    fallback = 0
    bloco = []
    em_pular = False
    contador = [0]

    def fecha_bloco():
        if not bloco:
            return
        txt = " ".join(bloco).strip()
        bloco.clear()
        if len(txt) < MIN_CHARS or len(txt) > MAX_CHARS:
            return
        if PULAR_BLOCO.search(txt[:80]):
            return
        contador[0] += 1
        paragrafos.append({
            "numero": f"{secao_num}.{contador[0]}",
            "secao": secao_titulo or "apresentação",
            "texto": txt,
        })

    for linha in texto_md.splitlines():
        if linha.startswith("#"):
            fecha_bloco()
            if linha.startswith("## "):
                fallback += 1
                titulo = linha.lstrip("#").strip()
                secao_num = _secao_num(titulo, fallback)
                secao_titulo = titulo
                contador[0] = 0
                em_pular = bool(PULAR_SECAO.search(titulo))
            # '#' sozinho é o título do artigo: não vira parágrafo
            continue
        if em_pular:
            continue
        if linha.strip():
            bloco.append(linha.strip())
        else:
            fecha_bloco()
    fecha_bloco()
    return paragrafos


def sincronizar(con):
    """Re-extrai parágrafos de todas as obras com arquivo .md."""
    resultado = {}
    for obra in db.obras(con):
        caminho = obra.get("caminho") or ""
        if not caminho.lower().endswith(".md"):
            continue
        arq = config.BASE / caminho  # caminho já vem com "storage/"
        try:
            texto = arq.read_text(encoding="utf-8")
        except OSError as exc:
            print(f"[paragrafos] {caminho} ilegível: {exc}", flush=True)
            continue
        pags = extrair(texto)
        db.sincronizar_paragrafos(con, obra["id"], pags)
        # id na chave: dois artigos podem começar com o mesmo título
        resultado[f"{obra['id']} {obra['titulo'][:40]}"] = len(pags)
        print(f"[paragrafos] '{obra['titulo'][:40]}' -> "
              f"{len(pags)} parágrafos", flush=True)
    return resultado


if __name__ == "__main__":
    con = db.conectar()
    db.iniciar()
    for titulo, n in sincronizar(con).items():
        print(f"  {n:4d}  {titulo}")
    con.close()
