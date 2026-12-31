"""Sintetizador: o leitor do acervo.

Roda em paralelo com o coletor, devagar de propósito. A cada ciclo
pega um lote de descobertas 'novo', manda pra LLM triar — o que
não serve vira 'descartado' com motivo (o acervo não acumula
lixo) — e mapeia cada sobrevivente pro parágrafo do artigo do
doutor que ela sustenta/complementa/contradiz.

Quando o catálogo aberto junta prova suficiente, fecha: gera o
arquivo do catálogo, avisa no Telegram e espera o doutor aprovar.
Aprovado, ele gera/atualiza o dossiê de cada artigo em
storage/dossies/ — o documento vivo que qualquer agente lê junto
com o artigo.
"""
import json
import re
import time
import urllib.request
from pathlib import Path

from . import config, db, embeddings, leitura, telegram

PAPEL_ORDEM = {"sustenta": 0, "complementa": 1, "contradiz": 2,
               "analogia": 3, "contexto": 4, "descarta": 5}

_FALHAS_LLM = {"n": 0, "avisado_em": 0.0}


def _registrar_falha_llm():
    """LLM fora (cota Workers AI?) não pode passar quieto:
    avisa no Telegram a cada 3 ciclos seguidos sem resposta,
    no máximo 1x/hora. O lote fica 'novo' e tenta de novo."""
    _FALHAS_LLM["n"] += 1
    agora = time.time()
    if _FALHAS_LLM["n"] < 3:
        return
    if agora - _FALHAS_LLM["avisado_em"] < 3600:
        return
    _FALHAS_LLM["avisado_em"] = agora
    telegram.avisar(
        "⚠️ <b>Datacenter: modelo fora do ar.</b>\n\n"
        f"{_FALHAS_LLM['n']} ciclos seguidos sem resposta "
        "do LLM — provável cota do Workers AI estourada. "
        "O coletor segue guardando tudo em silêncio; o "
        "sintetizador retoma sozinho quando voltar.")


def _registrar_sucesso_llm():
    _FALHAS_LLM["n"] = 0


def _catalogo_prompt(con, ids):
    """Só os parágrafos candidatos daquele lote — prompt cirúrgico
    em vez dos ~500 parágrafos inteiros."""
    if not ids:
        return ""
    marks = ",".join("?" for _ in ids)
    rows = con.execute(
        "SELECT p.*, o.titulo AS obra_titulo FROM paragrafos p "
        "JOIN obras o ON o.id=p.obra_id WHERE p.id IN (" + marks + ") "
        "ORDER BY p.ordem", ids).fetchall()
    linhas = []
    for p in rows:
        ini = re.sub(r"\s+", " ", p["texto"])[:45]
        obra = (p["obra_titulo"] or "")[:22]
        linhas.append(str(p["id"]) + "|" + obra + " §" + p["numero"]
                      + "|" + p["secao"][:30] + "|" + ini)
    return chr(10).join(linhas)


def _termos(item):
    """Palavras com peso da descoberta pro match FTS."""
    corpo = " ".join(str(item.get(k) or "")
                     for k in ("titulo", "resumo", "trecho"))
    corpo += " " + str(item.get("texto") or "")[:4000]
    toks = re.findall(r"[a-záàâãéêíóôõúç]{5,}", corpo.lower())
    vistos, saida = set(), []
    for tok in toks:
        if tok not in vistos:
            vistos.add(tok)
            saida.append(tok)
    return saida[:12]


def _itens_prompt(itens):
    linhas = []
    for d in itens:
        corpo = " ".join(str(d.get(k) or "")
                         for k in ("titulo", "resumo", "trecho"))
        corpo = re.sub(r"\s+", " ", corpo)[:600]
        conteudo = str(d.get("conteudo") or d.get("texto") or "")
        if conteudo:
            corpo += " ||CONTEUDO: " + conteudo[:1800]
        linhas.append(
            str(d["id"]) + "|" + str(d.get("fonte_nome", ""))
            + "|" + corpo)
    return "\n".join(linhas)


def _llm_lote(con, itens, cand_ids):
    """Uma chamada só pro lote inteiro. Devolve lista de dicts ou
    None se o LLM falhar (itens ficam 'novo' pra próxima rodada)."""
    if not (config.LLM_BASE_URL and config.LLM_API_KEY):
        return None
    catalogo = _catalogo_prompt(con, cand_ids)
    if not catalogo:
        return None
    tese = db.tese_ativa(con) or {}
    conceitos = ", ".join(db.conceitos_tese(con)[:15])
    prompt = (
        "TESE DO DOUTOR: " + str(tese.get("enunciado", ""))
        + " (linha: " + str(tese.get("titulo", "")) + "). "
        "A grade da pesquisa cobre: omissão estatal, "
        "fracionamento de demandas, ônus probatório, captura "
        "interpretativa, ausência de individualização, violência "
        "institucional, exclusão civil — a seleção que o Estado "
        "opera por filtro administrativo, sem ato explícito. "
        "Um documento só é prova se mostrar esse mecanismo em "
        "ação, não se só for do tema." + chr(10) + chr(10) +
        "Você é o sintetizador de provas de uma pesquisa. O doutor "
        "escreveu artigos (snapshot em parágrafos) e um coletor "
        "juntou descobertas da internet.\n\n"
        "PARÁGRAFOS DOS ARTIGOS (id|obra §número|seção|início):\n"
        + catalogo + "\n\nDESCOBERTAS "
        "(id|fonte|titulo+resumo+trecho; quando houver, "
        "||CONTEUDO: e o texto real da pagina lida):"
        + _itens_prompt(itens) + "\n\n"
        "Para CADA descoberta decida:\n"
        "- serve=false se for ruído, irrelevante ou fraco demais — "
        "o acervo não pode acumular merda;\n"
        "REGRA DE OURO: mencao de passagem do termo NAO e "
        "prova — serve=true so se o documento DOCUMENTA o "
        "mecanismo (caso concreto, lei, dado, decisao, "
        "depoimento). Portaria ou noticia que so usa a palavra "
        "segregacao ou eugenia noutro sentido = serve=false;"
        + "\n"

        "- serve=true: escolha o paragrafo_id MAIS específico "
        "ENTRE OS LISTADOS, e o papel: 'sustenta' (prova "
        "direta), 'complementa' (reforça/contextualiza), "
        "'contradiz' (questiona o argumento — vale ouro), "
        "'analogia' (OUTRO CASO que instancia o MESMO mecanismo da grade em contexto diferente — outro exército, outra instituição, outro país), 'contexto' (relacionado mas não prova nada).\n"
        "Responda SOMENTE um array JSON, um objeto por descoberta: "
        '[{"id":N,"serve":true,"motivo":"curto","paragrafo_id":N,'
        '"papel":"sustenta","mecanismo":"qual mecanismo da grade '
        'da eugenia burocrática a fonte instancia (ex: omissão '
        'estatal, fracionamento de demandas, ônus probatório, '
        'captura interpretativa, ausência de individualização, '
        'violência institucional) ou vazio","classe":"estrato '
        'social que o caso atinge, usando faixas oficiais: '
        'elite|classe_media|trabalhadora|baixa_renda|pobreza|'
        'extrema_pobreza|indigena_tradicional|misto|nao_se_aplica",'
        '"trecho":"a passagem EXATA e citavel do documento '
        '(max 300 chars, literal, sem parafrasear) que prova o '
        'ponto — ou vazio","justificativa":"1 frase falada pro '
        'doutor"}]. Sem markdown, sem texto fora do JSON.')
    corpo = json.dumps({
        "model": config.LLM_MODEL or "default",
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.2,
        "max_tokens": 3000,
    }).encode()
    req = urllib.request.Request(
        config.LLM_BASE_URL.rstrip("/") + "/chat/completions",
        data=corpo,
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + config.LLM_API_KEY})
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            resp = json.loads(r.read().decode())
        txt = (resp["choices"][0]["message"]["content"] or "")
        m = re.search(r"\[.*\]", txt, re.S)
        dados = json.loads(m.group(0)) if m else []
        if not isinstance(dados, list):
            return None
        return dados
    except Exception as exc:
        print(f"[sintese] LLM falhou: {exc}", flush=True)
        return None


def _aplicar(con, catalogo_id, itens, decisoes):
    """Grava triagem + vínculos. Devolve (avaliados, servem,
    descartados)."""
    por_id = {d["id"]: d for d in decisoes if isinstance(d, dict)}
    servem = descarta = 0
    for item in itens:
        dec = por_id.get(item["id"])
        if dec is None:
            continue  # LLM não opinou: fica 'novo' pra próxima vez
        serve = bool(dec.get("serve"))
        motivo = str(dec.get("motivo") or "")[:200]
        if not serve:
            db.descoberta_marcar(con, item["id"], "descartado",
                                 motivo)
            descarta += 1
            continue
        try:
            pid = int(dec.get("paragrafo_id") or 0) or None
        except (TypeError, ValueError):
            pid = None
        papel = str(dec.get("papel") or "contexto")
        if papel not in ("sustenta", "complementa", "contradiz",
                         "analogia", "contexto"):
            papel = "contexto"
        just = str(dec.get("justificativa") or "")[:400]
        mec = str(dec.get("mecanismo") or "")[:120]
        cls = str(dec.get("classe") or "")[:40]
        trecho = str(dec.get("trecho") or "")[:400]
        db.vinculo_inserir(con, catalogo_id, item["id"], pid,
                           papel, just, mec, cls, trecho)
        db.descoberta_marcar(con, item["id"], "avaliado", motivo)
        servem += 1
    con.commit()
    return len(por_id), servem, descarta


def _resumo_catalogo(con, cid):
    """Resumo falado do catálogo: contagens por artigo, mecanismo
    e classe — legível de uma olhada, sem telemetria."""
    vinc = db.catalogo_vinculos(con, cid)
    vivos = [v for v in vinc if v["papel"] != "descarta"]
    if not vivos:
        return ("📚 Catálogo #" + str(cid) + " fechou vazio — "
                "nada passou na triagem.")

    por_obra = {}
    for v in vivos:
        obra = (v.get("obra_titulo") or "geral")[:42]
        e = por_obra.setdefault(obra, {"sustenta": 0,
                                       "complementa": 0,
                                       "contradiz": 0,
                                       "analogia": 0,
                                       "contexto": 0})
        e[v["papel"] if v["papel"] in e else "contexto"] += 1

    linhas = ["📚 <b>Doutor, o catálogo #" + str(cid) + " fechou — "
              + str(len(vivos)) + " provas ligadas aos seus artigos."
              + BS + "n"]
    linhas.append("<b>Por artigo:</b>")
    for obra, c in por_obra.items():
        linhas.append(
            "• " + obra + " — " + str(sum(c.values())) + " provas "
            "(" + str(c["sustenta"]) + " sustentam · "
            + str(c["complementa"]) + " complementam · "
            + str(c["contradiz"]) + " contradizem · "
            + str(c.get("analogia", 0)) + " analogias)")

    mecanismos = {}
    for v in vivos:
        m = (v.get("mecanismo") or "").strip()
        if m and m.lower() not in ("vazio", "-"):
            mecanismos[m] = mecanismos.get(m, 0) + 1
    if mecanismos:
        linhas.append(BS + "n<b>Mecanismos da grade:</b>")
        for m, n in sorted(mecanismos.items(),
                           key=lambda x: -x[1])[:6]:
            linhas.append("• " + m + ": " + str(n))

    classes = {}
    for v in vivos:
        c = (v.get("classe") or "").strip()
        if c:
            classes[c] = classes.get(c, 0) + 1
    if classes:
        linhas.append(BS + "n<b>Em que classe o mecanismo morde:</b>")
        for c, n in sorted(classes.items(),
                           key=lambda x: -x[1]):
            linhas.append("• " + c.replace("_", " ") + ": " + str(n))

    contra = [v for v in vivos if v["papel"] == "contradiz"]
    if contra:
        linhas.append(BS + "n⚠️ <b>" + str(len(contra))
                      + " fonte(s) CONTRADIZEM argumentos seus</b> — "
                      "leia antes de citar.")
    return BS + "n".join(linhas)[:3500]


def _md_catalogo(con, cid):
    """O documento do catálogo: provas agrupadas por artigo e
    parágrafo, na ordem em que sustentam a escrita."""
    vinc = [v for v in db.catalogo_vinculos(con, cid)
            if v["papel"] != "descarta"]
    linhas = [
        f"# Catálogo de provas #{cid}",
        "",
        f"Fechado em {time.strftime('%d/%m/%Y %H:%M')}. "
        f"{len(vinc)} evidências ligadas aos artigos do doutor.",
        "",
    ]
    por_par = {}
    for v in vinc:
        chave = (v.get("obra_titulo") or "geral",
                 v.get("par_numero") or "—",
                 v.get("par_secao") or "")
        por_par.setdefault(chave, []).append(v)
    for (obra, num, secao), itens in por_par.items():
        linhas += ["", f"## {obra} — §{num} · {secao}", ""]
        for v in sorted(itens, key=lambda x: PAPEL_ORDEM.get(
                x["papel"], 9)):
            linhas.append(
                f"- **{v['papel'].upper()}** [{v['doc_titulo'][:80]}]"
                f"({v['url']}) — fonte: {v.get('fonte_nome','?')}"
                f" · {v.get('justificativa','')}")
    return "\n".join(linhas)


def fechar(con, cid):
    """Fecha o catálogo: resumo, arquivo md e aviso com botão."""
    vinc = db.catalogo_vinculos(con, cid)
    servem = sum(1 for v in vinc if v["papel"] != "descarta")
    resumo = _resumo_catalogo(con, cid)
    pasta = config.STORAGE / "catalogos"
    pasta.mkdir(parents=True, exist_ok=True)
    caminho = pasta / f"catalogo-{cid}.md"
    caminho.write_text(_md_catalogo(con, cid), encoding="utf-8")
    db.catalogo_fechar(con, cid, resumo)
    con.execute("UPDATE catalogos SET caminho=? WHERE id=?",
                (str(caminho), cid))
    con.commit()
    telegram.avisar_botoes(
        resumo + "\n\n👉 Aperta <b>Aprovar</b> se o recorte "
        "tá bom — aí eu gero os dossiês dos artigos.",
        [[{"text": "✅ Aprovar catálogo",
           "callback_data": f"apr:{cid}"},
          {"text": "🗑 Rejeitar e refazer",
           "callback_data": f"rej:{cid}"}]])
    print(f"[sintese] catálogo #{cid} fechado: {servem} provas",
          flush=True)
    return resumo


def _slug(titulo):
    s = re.sub(r"[^a-z0-9]+", "-", (titulo or "").lower())
    return s.strip("-")[:50] or "obra"


def gerar_dossies(con):
    """Um dossiê vivo por artigo: provas aprovadas agrupadas por
    parágrafo. Sempre reescrito do zero — é o documento que fica
    ao lado do artigo pra qualquer agente ler."""
    pasta = config.STORAGE / "dossies"
    pasta.mkdir(parents=True, exist_ok=True)
    obra_ids = {p["obra_id"] for p in db.paragrafos(con)}
    escritos = []
    for oid in obra_ids:
        obra = next((o for o in db.obras(con) if o["id"] == oid),
                    None)
        if not obra:
            continue
        rows = con.execute(
            "SELECT v.*, d.titulo AS doc_titulo, d.url, "
            "f.nome AS fonte_nome, p.numero AS par_numero, "
            "p.secao AS par_secao, p.texto AS par_texto "
            "FROM vinculos v "
            "JOIN descobertas d ON d.id=v.descoberta_id "
            "JOIN paragrafos p ON p.id=v.paragrafo_id "
            "JOIN fontes f ON f.id=d.fonte_id "
            "WHERE v.status='aprovado' AND p.obra_id=? "
            "ORDER BY p.ordem, v.id", (oid,)).fetchall()
        if not rows:
            continue
        linhas = [
            f"# Dossiê de provas — {obra['titulo']}",
            "",
            f"Obra: {obra['titulo']}"
            + (f" · DOI {obra['doi']}" if obra.get("doi") else ""),
            f"Atualizado em {time.strftime('%d/%m/%Y %H:%M')} · "
            f"{len(rows)} evidências aprovadas.",
            "",
            "> Documento vivo: o sintetizador reescreve este "
            "arquivo a cada catálogo aprovado. Os originais dos "
            "artigos nunca são tocados.",
            "",
        ]
        por_par = {}
        for r in rows:
            por_par.setdefault((r["par_numero"], r["par_secao"],
                                r["par_texto"]), []).append(r)
        for (num, secao, ptxt), itens in por_par.items():
            linhas += ["", f"## §{num} — {secao}", "",
                       f"*{ptxt[:220]}{'…' if len(ptxt) > 220 else ''}*",
                       ""]
            for v in sorted(itens, key=lambda x: PAPEL_ORDEM.get(
                    x["papel"], 9)):
                mec = (f" · ⚙ {v['mecanismo']}"
                       if v.get("mecanismo") else "")
                cls = (f" · 👥 {v['classe']}"
                       if v.get("classe") else "")
                linhas.append(
                    f"- **{v['papel'].upper()}** "
                    f"[{v['doc_titulo'][:90]}]({v['url']}) — "
                    f"{v['fonte_nome']}{mec}{cls} · "
                    f"{v['justificativa'] or ''}")
        caminho = pasta / f"dossie-{_slug(obra['titulo'])}.md"
        caminho.write_text("\n".join(linhas), encoding="utf-8")
        escritos.append(str(caminho))
    return escritos


def rejeitar(con, cid):
    """Doutor rejeitou: devolve os itens pra fila 'novo' — o
    próximo ciclo reprocessa com o prompt atual. O catálogo
    morre sem sujar o acervo."""
    cat = db.catalogo_id(con, cid)
    if not cat or cat["status"] != "aguardando":
        telegram.avisar(f"Catálogo #{cid} não está esperando "
                        "aprovação.")
        return
    ids = [r["descoberta_id"] for r in con.execute(
        "SELECT DISTINCT descoberta_id FROM vinculos "
        "WHERE catalogo_id=?", (cid,))]
    con.execute("DELETE FROM vinculos WHERE catalogo_id=?",
                (cid,))
    con.execute(
        "UPDATE catalogos SET status='rejeitado' WHERE id=?",
        (cid,))
    for did in ids:
        db.descoberta_marcar(con, did, "novo")
    con.commit()
    telegram.avisar(
        f"🗑 <b>Catálogo #{cid} rejeitado.</b> {len(ids)} itens "
        "voltaram pra fila — o sintetizador reprocessa tudo no "
        "próximo ciclo.")
    print(f"[sintese] catálogo #{cid} rejeitado, "
          f"{len(ids)} itens devolvidos", flush=True)


def aprovar(con, cid):
    """Doutor aprovou: marca vínculos, gera dossiês, avisa."""
    cat = db.catalogo_id(con, cid)
    if not cat or cat["status"] != "aguardando":
        telegram.avisar(f"Catálogo #{cid} não está esperando "
                        "aprovação (ou já foi aprovado).")
        return
    con.execute(
        "UPDATE vinculos SET status='aprovado' "
        "WHERE catalogo_id=?", (cid,))
    con.execute(
        "UPDATE catalogos SET status='aprovado', aprovado_em=? "
        "WHERE id=?", (time.time(), cid))
    con.commit()
    dossies = gerar_dossies(con)
    telegram.avisar(
        f"✅ <b>Catálogo #{cid} aprovado.</b>\n\n"
        f"Dossiês atualizados ({len(dossies)}):\n"
        + "\n".join(f"• <code>{d}</code>" for d in dossies)
        + "\n\nA partir daqui o sintetizador continua lendo o "
        "acervo e alimentando esses documentos — o artigo "
        "original fica intacto.")
    print(f"[sintese] catálogo #{cid} aprovado, "
          f"{len(dossies)} dossiês", flush=True)


def status(con):
    cat = db.catalogo_aberto(con)
    if not cat:
        return "Nenhum catálogo aberto."
    c = db.catalogo_contagem(con, cat["id"])
    horas = (time.time() - (cat["criado_em"] or 0)) / 3600
    return (f"Catálogo aberto #{cat['id']} há {horas:.0f}h: "
            f"{c['total']} itens ({c['descarta']} descartados)")


def rodar(con):
    """Um ciclo do sintetizador em funil:

    1. FTS cruza cada descoberta com os parágrafos do doutor —
       só quem tem sobreposição lexical vira candidato.
    2. Score baixo + zero candidatos = lixo: descarta sem LLM.
    3. O lote que sobra vai pra LLM UMA vez, vendo só os
       parágrafos candidatos — prompt pequeno, escolha cirúrgica.
    """
    from . import agente
    pend = db.descobertas_pendentes_sintese(
        con, config.SINTESE_LOTE)
    if not pend:
        return 0
    cat = db.catalogo_aberto(con)
    cid = cat["id"] if cat else db.catalogo_criar(con)

    para_llm, cand_ids = [], set()
    sem_ok = embeddings._disponivel()
    for item in pend:
        cands = db.paragrafos_candidatos(
            con, _termos(item), limite=6)
        if cands:
            cand_ids.update(c["id"] for c in cands)
        # casamento semântico: significado, não palavra —
        # "invisibilidade civil" encontra "exclusão documental"
        sims = []
        if sem_ok:
            texto_item = " ".join(
                str(item.get(k) or "")
                for k in ("titulo", "resumo", "trecho"))[:2000]
            sims = embeddings.similares_paragrafos(
                con, texto_item, k=6)
            cand_ids.update(pid for _, pid in sims)
        score, _, _ = agente._heuristica(
            {**item, "fonte_nome": item.get("fonte_nome"),
             "credibilidade": item.get("credibilidade")}, con)
        sem_max = sims[0][0] if sims else None
        lixo_sem = (sem_max is not None and sem_max < 0.30
                    and not cands)
        if (not cands and not sims and score < 20) or lixo_sem:
            db.descoberta_marcar(
                con, item["id"], "descartado",
                "sem sobreposição com os artigos")
            db.catalogo_atualizar_contadores(con, cid, 1, 0, 1)
            continue
        para_llm.append(item)
    if not para_llm:
        con.commit()
        return 0
    if len(cand_ids) > 90:  # teto do prompt: pega os mais prováveis
        cand_ids = set(sorted(cand_ids)[:90])
    # o sintetizador LÊ o documento de verdade antes de julgar
    for item in para_llm:
        leitura.enriquecer(item)
        time.sleep(0.5)
    decisoes = _llm_lote(con, para_llm, sorted(cand_ids))
    if decisoes is None:
        _registrar_falha_llm()
        return 0  # sem LLM ou falhou: tenta no próximo ciclo
    _registrar_sucesso_llm()
    avaliados, servem, descarta = _aplicar(con, cid, para_llm,
                                           decisoes)
    db.catalogo_atualizar_contadores(con, cid, avaliados,
                                     servem, descarta)
    cat = db.catalogo_id(con, cid)
    c = db.catalogo_contagem(con, cid)
    provas = c["total"] - c["descarta"]
    horas = (time.time() - (cat["criado_em"] or 0)) / 3600
    if provas >= config.SINTESE_FECHA_MIN or (
            horas >= config.SINTESE_MAX_HORAS and provas > 0):
        fechar(con, cid)
    return avaliados + len(pend) - len(para_llm)


def loop():
    """Thread paralela: dorme o intervalo e roda um ciclo."""
    while True:
        time.sleep(config.SINTESE_INTERVALO_SEG)
        try:
            con = db.conectar()
            db.iniciar()
            n = rodar(con)
            if n:
                print(f"[sintese] lote avaliado: {n} itens",
                      flush=True)
            con.close()
        except Exception as exc:
            print(f"[sintese] ERRO ciclo: {exc}", flush=True)


if __name__ == "__main__":
    con = db.conectar()
    db.iniciar()
    print(status(con))
    con.close()


def mapa_refutacao(con, texto):
    """O doutor digita a refutação que ouviu; o sistema devolve:
    1) quais parágrafos dos artigos ela ameaça;
    2) as evidências JÁ mapeadas que sustentam esses parágrafos
       (a resposta pronta);
    3) evidências que CONTRADIZEM (confirma se a refutação tem
       lastro real).
    """
    from . import agente
    termos = agente._tokens(texto)
    if not termos:
        return "Manda a refutação depois de /refutar — pelo menos "
        "uma frase."
    q = " OR ".join(sorted(termos)[:10])

    # 1) parágrafos ameaçados
    pags = con.execute(
        "SELECT p.id, p.numero, p.secao, o.titulo AS obra "
        "FROM par_fts f JOIN paragrafos p ON p.id=f.rowid "
        "JOIN obras o ON o.id=p.obra_id "
        "WHERE par_fts MATCH ? ORDER BY rank LIMIT 5",
        (q,)).fetchall()
    if not pags:
        return ("Essa refutação não encosta em nenhum parágrafo "
                "dos seus artigos — pode atacar a tese em si, "
                "não um ponto específico.")

    linhas = ["⚔️ <b>Mapa de refutação</b>\n"]
    pids = [p["id"] for p in pags]
    marks = ",".join("?" for _ in pids)

    # 2) evidências a favor (a resposta)
    favor = con.execute(
        "SELECT v.papel, v.justificativa, d.titulo, d.url, "
        "f.nome AS fonte, p.numero, o.titulo AS obra "
        "FROM vinculos v "
        "JOIN descobertas d ON d.id=v.descoberta_id "
        "JOIN paragrafos p ON p.id=v.paragrafo_id "
        "JOIN obras o ON o.id=p.obra_id "
        "JOIN fontes f ON f.id=d.fonte_id "
        "WHERE v.status='aprovado' AND v.papel IN "
        "('sustenta','complementa','analogia') AND p.id IN ("
        + marks + ") "
        "ORDER BY v.papel='sustenta' DESC LIMIT 8", pids).fetchall()

    # 3) o que contradiz (a refutação pode ter lastro)
    contra = con.execute(
        "SELECT v.justificativa, d.titulo, d.url, "
        "p.numero, o.titulo AS obra "
        "FROM vinculos v "
        "JOIN descobertas d ON d.id=v.descoberta_id "
        "JOIN paragrafos p ON p.id=v.paragrafo_id "
        "JOIN obras o ON o.id=p.obra_id "
        "WHERE v.status='aprovado' AND v.papel='contradiz' "
        "AND p.id IN (" + marks + ") LIMIT 5", pids).fetchall()

    for p in pags[:3]:
        linhas.append(f"\n🎯 <b>{p['obra'][:40]} §{p['numero']}</b> "
                      f"— {p['secao'][:50]}")
    if favor:
        linhas.append("\n✅ <b>Seu arsenal (evidências aprovadas):</b>")
        for v in favor[:6]:
            linhas.append(
                f"• [{v['papel'].upper()}] {v['titulo'][:60]} "
                f"— {v['fonte']}\n  🔗 {v['url']}")
    else:
        linhas.append("\n⚠️ Nenhuma evidência aprovada mapeada "
                      "nesses parágrafos ainda — o dossiê tá "
                      "magro aqui, cuidado ao responder.")
    if contra:
        linhas.append("\n🔴 <b>Atenção — o mapa já registra "
                      "contradições:</b>")
        for v in contra:
            linhas.append(f"• {v['titulo'][:60]} — {v['url']}")
    return "\n".join(linhas)[:3900]


def dica_diaria(con):
    """UMA dica por dia, bem estruturada: o melhor achado novo
    que já está mapeado — o ponteiro que o doutor pode citar.
    Roda no ciclo principal; meta guarda a data da última."""
    import datetime
    hoje = datetime.date.today().isoformat()
    if db_meta_get(con, "ultima_dica") == hoje:
        return False
    # melhor evidência mapeada ainda não transformada em dica:
    # sustenta ou contradiz, de preferência com trecho citável
    row = con.execute(
        "SELECT d.*, v.papel, v.mecanismo, v.classe, v.trecho, "
        "v.justificativa, p.numero AS par_numero, f.nome AS fonte_nome, "
        "p.secao AS par_secao, o.titulo AS obra "
        "FROM vinculos v "
        "JOIN descobertas d ON d.id=v.descoberta_id "
        "JOIN paragrafos p ON p.id=v.paragrafo_id "
        "JOIN obras o ON o.id=p.obra_id "
        "JOIN fontes f ON f.id=d.fonte_id "
        "WHERE d.status='avaliado' "
        "ORDER BY CASE v.papel WHEN 'contradiz' THEN 0 "
        "WHEN 'sustenta' THEN 1 WHEN 'complementa' THEN 2 "
        "ELSE 3 END, (v.trecho != '') DESC, d.score DESC "
        "LIMIT 1"
    ).fetchone()
    if not row:
        return False
    d = dict(row)
    rotulos = {"sustenta": ("💡", "Dica", "sustenta"),
               "contradiz": ("🚨", "Alerta de refutacao", "vai CONTRA"),
               "complementa": ("📎", "Complemento", "complementa"),
               "contexto": ("🗂", "Contexto", "da contexto")}
    emoji, nome, verbo = rotulos.get(
        d["papel"], ("💡", "Dica", "relaciona-se a"))
    pesado = (d["papel"] in ("sustenta", "contradiz")
              and bool(d.get("trecho")))
    if pesado:
        emoji, nome = "🏆", "Achado pesado"
    partes = [f"{emoji} <b>{nome} do dia, doutor:</b>\n"]
    if d["obra"]:
        partes.append(f"Isso aqui {verbo} o que voce "
                      f"argumenta em <b>{d['obra'][:45]}</b>"
                      + (f" §{d['par_numero']}" if d.get(
                          "par_numero") else "") + ".\n")
    partes.append(f"📄 <b>{d['titulo'][:90]}</b>\n")
    partes.append(f"🗣️ {d['justificativa']}\n")
    if d.get("trecho"):
        partes.append(f"💬 Cite assim: <i>“{d['trecho'][:350]}”</i>"
                      "\n")
    partes.append(f"🔗 <a href=\"{telegram._esc_url(d['url'])}\">"
                  f"{d.get('fonte_nome') or 'fonte'}</a>"
                  + (f" · ⚙ {d['mecanismo']}" if d.get(
                      "mecanismo") else "")
                  + (f" · 👥 {d['classe']}" if d.get(
                      "classe") else "") + "\n")
    telegram.avisar("".join(partes)[:3900])
    db_descoberta_marcar(con, d["id"], "dica")
    db_meta_set(con, "ultima_dica", hoje)
    print(f"[sintese] dica diária enviada (desc #{d['id']})",
          flush=True)
    return True


def db_meta_get(con, chave):
    row = con.execute("SELECT valor FROM meta WHERE chave=?",
                      (chave,)).fetchone()
    return row["valor"] if row else ""


def db_meta_set(con, chave, valor):
    con.execute(
        "INSERT INTO meta(chave,valor) VALUES(?,?) "
        "ON CONFLICT(chave) DO UPDATE SET valor=excluded.valor",
        (chave, str(valor)))
    con.commit()


def db_descoberta_marcar(con, did, status):
    con.execute("UPDATE descobertas SET status=? WHERE id=?",
                (status, did))
    con.commit()
