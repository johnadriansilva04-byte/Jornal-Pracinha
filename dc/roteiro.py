"""A Metamorfose: o Datacenter Pracinha como produtor de roteiros.

Pega evidências APROVADAS (vínculo aprovado em catálogo aprovado),
pede ao LLM um roteiro no contrato do Pracinha (novo/roteiros.aprovar)
e mantém o estoque de `roteiros-programados.json` no cofre do bot
reposto — a série metamorfose das 06h30 vira documentário diário
do motor, um episódio por achado.

Sem LLM configurado ou sem cofre, não faz nada: a esteira do bot
segue pausando esperando roteiro, como antes.
"""

import json
import urllib.request
import urllib.error
from datetime import date, datetime, timedelta, timezone

from . import config, db, llm

SERIE = "metamorfose"
FUSO = timezone(timedelta(hours=-3))
ESTOQUE_ALVO = 4
_BUCKET = "docs"
_OBJETO = "roteiros-programados.json"

# Regra da grade do bot (novo/grade.py): vaga das 06h30 rotaciona
# entre estas três séries, com deslocamento -1 a partir de _ANCORA.
# Metamorfose é a do meio: entra quando (dia - ANCORA) % 3 == 2.
_ANCORA = date(2026, 12, 28)
_SERIES_0630 = ("personagens", "metamorfose", "ciencia")
_DESLOC_0630 = -1


def _e_supabase():
    return bool(config._get("SUPABASE_RESERVA_URL")
                and config._get("SUPABASE_RESERVA_KEY"))


def _proxima_vaga(agora=None):
    """Próximo datetime 06:30 (-03:00) cuja série predestinada é
    metamorfose, estritamente depois de `agora`."""
    agora = agora or datetime.now(FUSO)
    dia = agora.date()
    for _ in range(10):
        delta = (dia - _ANCORA).days
        if _SERIES_0630[(delta + _DESLOC_0630) % len(_SERIES_0630)] == SERIE:
            vaga = datetime(dia.year, dia.month, dia.day, 6, 30,
                            tzinfo=FUSO)
            if vaga > agora:
                return vaga
        dia += timedelta(days=1)
    return None


def _evidencias(con):
    """Achados aprovados: vínculo aprovado em catálogo aprovado,
    dos papéis que viram episódio (prova e casos análogos)."""
    return con.execute(
        "SELECT v.id, v.papel, v.mecanismo, v.classe, v.trecho,"
        " d.id AS did, d.titulo, d.url, f.nome AS fonte,"
        " p.texto AS paragrafo"
        " FROM vinculos v"
        " JOIN catalogos c ON c.id = v.catalogo_id"
        " JOIN descobertas d ON d.id = v.descoberta_id"
        " JOIN fontes f ON f.id = d.fonte_id"
        " LEFT JOIN paragrafos p ON p.id = v.paragrafo_id"
        " WHERE v.status='aprovado' AND c.status='aprovado'"
        " AND v.papel IN ('sustenta','contradiz','complementa','analogia')"
        # o mais picante primeiro: contradiz e sustenta com trecho
        # concreto rendem o melhor gancho de abertura
        " ORDER BY CASE v.papel"
        " WHEN 'contradiz' THEN 0 WHEN 'sustenta' THEN 1"
        " WHEN 'complementa' THEN 2 ELSE 3 END,"
        " CASE WHEN v.trecho IS NOT NULL AND v.trecho != ''"
        " THEN 0 ELSE 1 END, v.id").fetchall()


def _usados(con):
    try:
        row = con.execute(
            "SELECT valor FROM meta WHERE chave='roteiro_descobertas'"
        ).fetchone()
        return set(json.loads(row["valor"] if row else "[]"))
    except Exception:
        return set()


def _marcar_usado(con, vid):
    usados = _usados(con)
    usados.add(str(vid))
    con.execute(
        "INSERT INTO meta(chave,valor) VALUES('roteiro_descobertas',?)"
        " ON CONFLICT(chave) DO UPDATE SET valor=excluded.valor",
        (json.dumps(sorted(usados)),))


def _ler_programados():
    url = config._get("SUPABASE_RESERVA_URL").rstrip("/")
    key = config._get("SUPABASE_RESERVA_KEY")
    req = urllib.request.Request(
        f"{url}/storage/v1/object/{_BUCKET}/{_OBJETO}",
        headers={"apikey": key, "Authorization": f"Bearer {key}"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            dados = json.loads(r.read().decode())
            return dados if isinstance(dados, list) else []
    except urllib.error.HTTPError as e:
        if e.code in (400, 404):
            return []
        raise
    except Exception:
        return []


def _gravar_programados(itens):
    url = config._get("SUPABASE_RESERVA_URL").rstrip("/")
    key = config._get("SUPABASE_RESERVA_KEY")
    corpo = json.dumps(itens, ensure_ascii=False).encode()
    req = urllib.request.Request(
        f"{url}/storage/v1/object/{_BUCKET}/{_OBJETO}",
        data=corpo, method="POST",
        headers={"apikey": key, "Authorization": f"Bearer {key}",
                 "Content-Type": "application/json", "x-upsert": "true"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.status < 300


def _prompt(ev):
    return f"""Você escreve roteiros de vídeo curto (~45s) da série
de documentário "A METAMORFOSE" do Pracinha. O episódio nasce de UM
documento real que um motor de pesquisa aprovou como prova.

REGRAS DURAS (roteiro reprovado se quebrar):
- texto falado: entre 85 e 125 palavras
- a frase "Comenta a palavra METAMORFOSE" aparece exatamente UMA vez
- exatamente uma pergunta com "?"
- proibido escrever "sim ou não"
- os 2 primeiros segundos precisam de dado concreto: número, nome ou data
- voz do Pracinha: "a gente estudou", "o documento mostra" — nunca
  fala do doutor em terceira pessoa
- conteúdo: o CASO do documento contado como história (quem, onde,
  quando, o que o papel mostra). Não afirme além do que a evidência
  sustenta; se o papel for "contradiz" ou "analogia", deixe claro
  que é outro caso do mesmo mecanismo.
- ponte com a tese: o episódio EXISTE pra mostrar o mecanismo da
  tese agindo na vida real — conecte o caso ao argumento do
  parágrafo da tese quando isso fortalecer a história, sem virar
  aula. Se o trecho citar outros autores ou estudos, pode citá-los
  pelo nome como fonte da informação.

EVIDÊNCIA APROVADA:
- título do documento: {ev["titulo"]}
- fonte: {ev["url"] or ev["fonte"] or ""}
- papel na tese: {ev["papel"]} ({ev["mecanismo"] or ""}, {ev["classe"] or ""})
- trecho do documento: {(ev["trecho"] or "")[:800]}
- parágrafo da tese que ela toca: {(ev["paragrafo"] or "")[:800]}

Responda SÓ com JSON, sem markdown:
{{"tema":"assunto em 6-10 palavras","pesquisa":"1-2 frases de contexto com a fonte","fonte":"nome da fonte","busca":["2-4 termos pra achar imagem/filme de arquivo"],"termos":["2-4 palavras-chave do tema"],"cenas":[{{"visual":"acao|rosto|paisagem|detalhe","descricao":"o que aparece"}}],"cta":"METAMORFOSE","roteiro":"o texto falado completo"}}"""


def _gerar_roteiro(ev):
    dados = llm.json_resposta(_prompt(ev), max_tokens=900)
    roteiro = str(dados.get("roteiro") or "")
    n = len(roteiro.split())
    if not (85 <= n <= 125) or roteiro.count("Comenta a palavra") != 1:
        raise RuntimeError(f"roteiro fora do contrato ({n} palavras)")
    dados["serie"] = SERIE
    dados["usado"] = False
    return dados


def programar(con, alvo=ESTOQUE_ALVO):
    """Repõe o estoque de roteiros metamorfose no cofre do bot.

    Devolve quantos episódios foram programados nesta chamada.
    """
    if not (_e_supabase() and llm.configurado()):
        return 0
    itens = _ler_programados()
    agora = datetime.now(FUSO)
    futuros = [i for i in itens
               if i.get("serie") == SERIE
               and i.get("status") in ("pronto", "producao")
               and str(i.get("quando") or "") > agora.isoformat()]
    if len(futuros) >= alvo:
        return 0
    usados = _usados(con)
    feitas = 0
    cursor = agora
    for ev in _evidencias(con):
        if len(futuros) >= alvo:
            break
        if str(ev["id"]) in usados:
            continue
        try:
            roteiro = _gerar_roteiro(ev)
        except Exception as exc:
            print(f"[roteiro] evidência {ev['id']} reprovada: {exc}",
                  flush=True)
            continue
        vaga = _proxima_vaga(cursor)
        if vaga is None:
            break
        cursor = vaga
        quando = vaga.isoformat(timespec="seconds")
        item = {
            "id": f"{SERIE}-{vaga:%Y-%m-%d-%H%M}",
            "serie": SERIE,
            "quando": quando,
            "roteiro": roteiro,
            "status": "pronto",
            "tentativas": 0,
            "erro": "",
            "criado_em": datetime.now(FUSO).isoformat(timespec="seconds"),
        }
        itens.append(item)
        futuros.append(item)
        _marcar_usado(con, ev["id"])
        feitas += 1
        print(f"[roteiro] metamorfose programada: {quando} — "
              f"{roteiro.get('tema')}", flush=True)
    if feitas:
        _gravar_programados(itens)
    return feitas
