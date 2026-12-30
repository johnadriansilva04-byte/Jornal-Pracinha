"""Worker do Datacenter Pracinha.

Loop: comandos do Telegram -> conectores devidos -> score -> digest.
Um processo só, stdlib only, dorme entre ciclos.
"""
import json
import sys
import time

from . import (agente, arquivo, config, db, paragrafos,
               sintese, telegram, vocabulario)
from .coleta import base

CONECTORES = {}


def _carregar_conectores():
    # registro explícito: nome_da_fonte -> função coletar()
    from .coleta import (acervos, crossref, dou, gdelt,
                         snowball, zenodo, zenodo_proprio)
    return {"gdelt-global": gdelt.coletar,
            "gdelt-br": gdelt.coletar,
            "gdelt-casos": gdelt.coletar,
            "dou": dou.coletar,
            "zenodo": zenodo.coletar,
            "crossref": crossref.coletar,
            "zenodo-acervo": zenodo_proprio.coletar,
            "archive-org": acervos.coletar_archive_org,
            "google-books": acervos.coletar_google_books,
            "hathitrust": acervos.coletar_hathitrust,
            "openalex": acervos.coletar_openalex,
            "doaj": acervos.coletar_doaj,
            "europe-pmc": acervos.coletar_europe_pmc,
            "snowball": snowball.coletar}


def _meta_get(con, chave, padrao=""):
    row = con.execute("SELECT valor FROM meta WHERE chave=?",
                      (chave,)).fetchone()
    return row["valor"] if row else padrao


def _meta_set(con, chave, valor):
    con.execute(
        "INSERT INTO meta(chave,valor) VALUES(?,?) "
        "ON CONFLICT(chave) DO UPDATE SET valor=excluded.valor",
        (chave, str(valor)))
    con.commit()


def _processar_comandos(con, offset):
    acoes, novo_offset = telegram.comandos_pendentes(offset)
    for a in acoes:
        if a.get("tipo") == "texto":
            _processar_texto(con, a["acao"])
            continue
        dados = a["acao"]
        if dados.startswith("rej:"):
            try:
                sintese.rejeitar(con, int(dados.split(":", 1)[1]))
            except ValueError:
                pass
            telegram.responder_callback(a.get("query_id") or "",
                                        "Catálogo rejeitado")
            continue
        if dados.startswith("apr"):
            try:
                sintese.aprovar(con, int(dados.split(":", 1)[1]))
            except ValueError:
                pass
            telegram.responder_callback(a.get("query_id") or "",
                                        "Catálogo recebido")
            continue
        if dados.startswith("arc:"):
            try:
                did = int(dados.split(":", 1)[1])
            except ValueError:
                continue
            row = con.execute(
                "SELECT * FROM descobertas WHERE id=?",
                (did,)).fetchone()
            if not row:
                continue
            caminho, msg = arquivo.arquivar(dict(row))
            if caminho:
                db.arquivar(con, did, caminho)
                telegram.avisar(
                    f"📥 <b>Arquivado</b> #{did}\n\n{msg}\n"
                    f"💾 <code>{caminho}</code>")
            else:
                telegram.avisar(f"⚠️ Arquivo #{did} falhou: {msg}")
        elif dados == "busca":
            telegram.avisar(
                "🔎 Manda assim: <code>/buscar eugenia</code> "
                "ou <code>/stats</code>")
    return novo_offset


def _processar_texto(con, texto):
    """Comandos digitados no chat: /buscar termo, /stats."""
    partes = texto.strip().split(None, 1)
    cmd = partes[0].lstrip("/").lower() if partes else ""
    if cmd == "buscar" and len(partes) > 1:
        achados = db.buscar(con, partes[1], limite=5)
        if not achados:
            telegram.avisar(f"Nada no acervo pra “{partes[1]}”.")
            return
        linhas = [f"🔎 <b>{len(achados)} achados</b> para "
                  f"“{partes[1]}”\n"]
        for d in achados:
            linhas.append(
                f"• <a href=\"{telegram._esc_url(d['url'])}\">"
                f"{telegram._esc(d['titulo'] or d['url'])}</a> "
                f"· score {d['score']}")
        telegram.avisar("\n".join(linhas)[:4000])
    elif cmd == "refutar" and len(partes) > 1:
        telegram.avisar(sintese.mapa_refutacao(con, partes[1]))
    elif cmd == "sintese":
        telegram.avisar("🧬 " + sintese.status(con))
    elif cmd == "digest":
        pend = db.pendentes_digest(con)
        if not pend:
            telegram.avisar("Acervo em dia — nada novo pendente.")
            return
        n = telegram.digest(pend)
        if n:
            db.marcar_notificado(
                con, [d["id"] for d in pend[:n]])
    elif cmd == "stats":
        s = db.stats(con)
        telegram.avisar(
            "📊 <b>Datacenter</b>\n\n"
            f"descobertas: {s['descobertas']}\n"
            f"notificadas: {s['notificadas']}\n"
            f"fontes ativas: {s['fontes']}")


def _coletar(con, conectores):
    """Roda os conectores devidos e grava descobertas novas."""
    from . import db as _db
    novas = 0
    for fonte in db.fontes_devidas(con):
        func = conectores.get(fonte["nome"])
        if not func:
            print(f"[coleta] {fonte['nome']} sem conector registrado "
                  "— fonte dormindo", flush=True)
            continue
        try:
            itens = func(dict(fonte), con) or []
        except Exception as exc:
            print(f"[coleta] {fonte['nome']} falhou: {exc}", flush=True)
            db.marcar_run(con, fonte)
            continue
        db.marcar_run(con, fonte)
        for item in itens:
            h = base.url_hash(item.get("url") or "")
            if not h or db.url_ja_existe(con, h):
                continue
            fid = db.fonte_id(con, fonte["nome"])
            tese = db.tese_ativa(con)
            score, rel, tipo = agente.avaliar(
                {**item, "fonte_nome": fonte["nome"],
                 "credibilidade": fonte["credibilidade"]}, con)
            did = db.inserir_descoberta(
                con, fonte_id=fid, url=item["url"], url_hash=h,
                titulo=item.get("titulo") or "",
                resumo=item.get("resumo") or "",
                trecho=item.get("trecho") or "",
                tipo=item.get("tipo") or "noticia",
                data_pub=item.get("data_pub") or "",
                data_evento=item.get("data_evento") or "",
                pais=item.get("pais") or "",
                lingua=item.get("lingua") or "",
                score=score, status="novo",
                tese_id=tese["id"] if tese else None,
                relevancia=rel,
                payload=json.dumps(item.get("payload") or {},
                                   ensure_ascii=False))
            if did:
                novas += 1
        time.sleep(6)  # gentileza com as fontes
    return novas


def _ler_tese(con):
    """Carrega a tese no motor: artigos -> parágrafos -> nomes ->
    vocabulário de busca. Sem isso o motor aponta pra tese e não
    lê: busca por palavra do config, e Barbacena nunca aparece.
    """
    novas = db.sincronizar_obras(con)
    pags = paragrafos.sincronizar(con)
    vocab = vocabulario.atualizar(con)
    print(f"[datacenter] tese lida: {sum(pags.values())} parágrafos, "
          f"{len(vocab['pt'])} termos, {len(vocab['nomes'])} nomes "
          f"({novas} artigo(s) novo(s))", flush=True)
    return vocab


def main():
    db.iniciar()
    con = db.conectar()
    conectores = _carregar_conectores()
    try:
        _ler_tese(con)
    except Exception as exc:
        print(f"[datacenter] leitura da tese falhou: {exc}", flush=True)
    import threading
    threading.Thread(target=sintese.loop, daemon=True).start()
    offset = int(_meta_get(con, "tg_offset", 0) or 0)
    print(f"[datacenter] no ar — ciclo {config.CICLO_SEG}s, "
          f"limiar {config.LIMIAR}, telegram "
          f"{'ok' if telegram.configurado() else 'SEM TOKEN'}",
          flush=True)
    while True:
        try:
            offset = _processar_comandos(con, offset)
            _meta_set(con, "tg_offset", offset)
            # comandos digitados chegam como mensagem, não callback —
            # getUpdates com allowed_updates=callback_query não os vê;
            # segunda chamada sem filtro cobre texto.
            # antes de coletar, relê a tese: artigo editado muda a
            # consulta sozinho
            try:
                vocabulario.atualizar(con)
            except Exception:
                pass
            novas = _coletar(con, conectores)
            try:
                sintese.dica_diaria(con)
            except Exception as exc:
                print(f"[datacenter] dica falhou: {exc}", flush=True)
            pend = (db.pendentes_digest(con)
                    if not config.ACUMULO else [])
            if pend:
                n = telegram.digest(pend)
                if n:
                    # marca só o que o Telegram aceitou de verdade
                    db.marcar_notificado(con,
                                         [d["id"] for d in pend[:n]])
                    print(f"[datacenter] digest: {n} novidades",
                          flush=True)
            if novas:
                print(f"[datacenter] {novas} descobertas novas",
                      flush=True)
        except KeyboardInterrupt:
            break
        except Exception as exc:
            print(f"[datacenter] ERRO_ALTO ciclo: {exc}", flush=True)
        time.sleep(config.CICLO_SEG)


if __name__ == "__main__":
    sys.exit(main())
