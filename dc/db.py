"""Banco do Datacenter: SQLite + FTS5. Um arquivo, zero RAM extra.

Duas camadas: corpus público (fontes/descobertas, compartilhável)
e pesquisa privada (teses/ramos/avaliações, por conta — hoje só a
sua; account_id já nasce na tabela pra multi-usuário futuro).
"""
import json
import re
import sqlite3
import time
from pathlib import Path

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS teses(
  id INTEGER PRIMARY KEY,
  titulo TEXT NOT NULL,
  enunciado TEXT NOT NULL,
  conceitos TEXT NOT NULL DEFAULT '[]',
  ativa INTEGER NOT NULL DEFAULT 1,
  criado_em REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS ramos(
  id INTEGER PRIMARY KEY,
  tese_id INTEGER NOT NULL REFERENCES teses(id),
  pai_id INTEGER REFERENCES ramos(id),
  nome TEXT NOT NULL,
  descricao TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS fontes(
  id INTEGER PRIMARY KEY,
  nome TEXT UNIQUE NOT NULL,
  tipo TEXT NOT NULL,
  base TEXT NOT NULL,
  credibilidade TEXT NOT NULL DEFAULT 'jornalismo',
  idioma TEXT DEFAULT 'pt',
  intervalo_min INTEGER NOT NULL DEFAULT 60,
  cursor TEXT DEFAULT '',
  ativa INTEGER NOT NULL DEFAULT 1,
  ultimo_run REAL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS descobertas(
  id INTEGER PRIMARY KEY,
  fonte_id INTEGER NOT NULL REFERENCES fontes(id),
  url TEXT NOT NULL,
  url_hash TEXT NOT NULL UNIQUE,
  titulo TEXT NOT NULL DEFAULT '',
  resumo TEXT DEFAULT '',
  trecho TEXT DEFAULT '',
  tipo TEXT DEFAULT 'noticia',
  data_pub TEXT DEFAULT '',
  data_evento TEXT DEFAULT '',
  pais TEXT DEFAULT '',
  lingua TEXT DEFAULT '',
  doi TEXT DEFAULT '',
  score INTEGER DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'novo',
  tese_id INTEGER REFERENCES teses(id),
  ramo_id INTEGER REFERENCES ramos(id),
  relevancia TEXT DEFAULT '',
  arquivado_path TEXT DEFAULT '',
  payload TEXT DEFAULT '{}',
  criado_em REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS despacho(
  id INTEGER PRIMARY KEY,
  descoberta_id INTEGER,
  url_hash TEXT UNIQUE,
  titulo TEXT DEFAULT '',
  doi TEXT DEFAULT '',
  url TEXT DEFAULT '',
  fonte TEXT DEFAULT '',
  motivo TEXT DEFAULT '',
  criado_em REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_desc_score ON descobertas(score DESC);
CREATE INDEX IF NOT EXISTS ix_desc_status ON descobertas(status);
CREATE VIRTUAL TABLE IF NOT EXISTS desc_fts USING fts5(
  titulo, resumo, trecho, content='descobertas');
CREATE TRIGGER IF NOT EXISTS desc_ai AFTER INSERT ON descobertas BEGIN
  INSERT INTO desc_fts(rowid, titulo, resumo, trecho)
  VALUES (new.id, new.titulo, new.resumo, new.trecho);
END;
CREATE TRIGGER IF NOT EXISTS desc_ad AFTER DELETE ON descobertas BEGIN
  INSERT INTO desc_fts(desc_fts, rowid, titulo, resumo, trecho)
  VALUES ('delete', old.id, old.titulo, old.resumo, old.trecho);
END;
CREATE TABLE IF NOT EXISTS obras(
  id INTEGER PRIMARY KEY,
  titulo TEXT NOT NULL,
  resumo TEXT DEFAULT '',
  doi TEXT DEFAULT '',
  caminho TEXT DEFAULT '',
  secoes TEXT DEFAULT '[]',
  conceitos TEXT DEFAULT '[]',
  criado_em REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS paragrafos(
  id INTEGER PRIMARY KEY,
  obra_id INTEGER NOT NULL REFERENCES obras(id),
  numero TEXT NOT NULL,
  secao TEXT NOT NULL DEFAULT '',
  ordem INTEGER NOT NULL,
  texto TEXT NOT NULL,
  resumo TEXT DEFAULT '',
  criado_em REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_par_obras ON paragrafos(obra_id);
CREATE TABLE IF NOT EXISTS catalogos(
  id INTEGER PRIMARY KEY,
  status TEXT NOT NULL DEFAULT 'aberto',
  itens_avaliados INTEGER NOT NULL DEFAULT 0,
  servem INTEGER NOT NULL DEFAULT 0,
  descartados INTEGER NOT NULL DEFAULT 0,
  resumo TEXT DEFAULT '',
  caminho TEXT DEFAULT '',
  criado_em REAL NOT NULL,
  fechado_em REAL,
  aprovado_em REAL
);
CREATE TABLE IF NOT EXISTS vinculos(
  id INTEGER PRIMARY KEY,
  catalogo_id INTEGER NOT NULL REFERENCES catalogos(id),
  descoberta_id INTEGER NOT NULL REFERENCES descobertas(id),
  paragrafo_id INTEGER REFERENCES paragrafos(id),
  papel TEXT NOT NULL DEFAULT 'contexto',
  mecanismo TEXT DEFAULT '',
  classe TEXT DEFAULT '',
  trecho TEXT DEFAULT '',
  justificativa TEXT DEFAULT '',
  status TEXT NOT NULL DEFAULT 'proposto',
  criado_em REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_vin_cat ON vinculos(catalogo_id);
CREATE INDEX IF NOT EXISTS ix_vin_desc ON vinculos(descoberta_id);
CREATE VIRTUAL TABLE IF NOT EXISTS par_fts USING fts5(
  texto, secao, content='paragrafos');
-- par_fts é external-content: o índice se reconstrói com
-- "INSERT INTO par_fts(par_fts) VALUES('rebuild')" depois de
-- sincronizar_paragrafos (trigger delete corrompia o índice).
CREATE TABLE IF NOT EXISTS meta(
  chave TEXT PRIMARY KEY,
  valor TEXT NOT NULL
);
"""


def conectar():
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(config.DB_PATH), timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA foreign_keys=ON")
    return con


def iniciar():
    con = conectar()
    con.executescript(SCHEMA)
    try:
        con.execute("ALTER TABLE descobertas ADD COLUMN motivo TEXT DEFAULT ''")
    except sqlite3.OperationalError:
        pass  # coluna já existe
    for col in ("mecanismo", "classe", "trecho"):
        try:
            con.execute(f"ALTER TABLE vinculos ADD COLUMN {col} TEXT DEFAULT ''")
        except sqlite3.OperationalError:
            pass
    try:
        con.execute("ALTER TABLE descobertas ADD COLUMN doi TEXT DEFAULT ''")
    except sqlite3.OperationalError:
        pass
    try:
        con.execute(
            "ALTER TABLE descobertas ADD COLUMN snowball_em REAL DEFAULT 0")
    except sqlite3.OperationalError:
        pass
    _migrar(con)
    con.commit()
    _semente(con)
    con.close()


def _colunas(con, tabela):
    return {r["name"] for r in con.execute(
        f"PRAGMA table_info({tabela})").fetchall()}


def _migrar(con):
    """ALTER TABLE aditivo: banco antigo ganha coluna nova sem
    perder descoberta nenhuma."""
    novas = {
        "descobertas": [("texto", "TEXT DEFAULT ''"),
                        ("lido_em", "REAL DEFAULT 0"),
                        ("tmp_path", "TEXT DEFAULT ''"),
                        ("motivo", "TEXT DEFAULT ''")],
    }
    for tabela, colunas in novas.items():
        existentes = _colunas(con, tabela)
        for nome, tipo in colunas:
            if nome not in existentes:
                con.execute(f"ALTER TABLE {tabela} ADD COLUMN "
                            f"{nome} {tipo}")
    con.commit()


def _semente(con):
    """Primeira subida: tese inicial + fontes iniciais."""
    if not con.execute("SELECT 1 FROM teses LIMIT 1").fetchone():
        cur = con.execute(
            "INSERT INTO teses(titulo,enunciado,conceitos,criado_em)"
            " VALUES(?,?,?,?)",
            (config.TESE_INICIAL["titulo"],
             config.TESE_INICIAL["enunciado"],
             json.dumps(config.TESE_INICIAL["conceitos"],
                        ensure_ascii=False), time.time()))
        tese_id = cur.lastrowid
        for nome in ("fundamentos-historicos", "legislacao",
                     "instituicoes", "evidencias-cientificas",
                     "contradicoes", "sintese"):
            con.execute(
                "INSERT INTO ramos(tese_id,nome) VALUES(?,?)",
                (tese_id, nome))
    for nome, tipo, base, cred, intervalo, idioma in config.FONTES_INICIAIS:
        con.execute(
            "INSERT OR IGNORE INTO fontes(nome,tipo,base,credibilidade,"
            "intervalo_min,idioma) VALUES(?,?,?,?,?,?)",
            (nome, tipo, base, cred, intervalo, idioma))
    con.commit()
    sincronizar_obras(con)


def tese_ativa(con):
    row = con.execute(
        "SELECT * FROM teses WHERE ativa=1 ORDER BY id LIMIT 1"
    ).fetchone()
    return dict(row) if row else None


def conceitos_tese(con):
    """Vocabulário de busca, na ordem em que o motor confia:

    1. o que a TESE declara — palavras-chave e seções mineradas
       dos artigos, mais os nomes próprios que ela cita;
    2. o seed do config, que só existe pro primeiro boot, antes
       de o acervo do doutor ser lido.

    Todo coletor que busca "conceitos da tese" herda isso: a
    consulta sai da tese, não de lista digitada.
    """
    tese = tese_ativa(con)
    if not tese:
        return []
    lista = []
    try:
        from . import vocabulario
        v = vocabulario.atuais(con)
        lista += v["pt"] + v["nomes"]
    except Exception:
        pass
    lista += json.loads(tese["conceitos"] or "[]")
    lista += list(config.CASOS_CONHECIDOS)
    vistos, saida = set(), []
    for termo in lista:
        chave = (termo or "").strip().lower()
        if not chave or chave in vistos:
            continue
        vistos.add(chave)
        saida.append(termo.strip())
    return saida


def sincronizar_obras(con):
    """Cadastra os artigos do doutor (storage/*.md) no banco.

    Sem isso o motor fica sem a tese pra ler: nenhum parágrafo,
    nenhuma entidade, e a busca volta pro seed do config. É o
    primeiro elo da cadeia tese -> parágrafos -> entidades ->
    vocabulário -> consulta.
    """
    existentes = {o["caminho"] for o in obras(con)}
    novas = 0
    for arq in sorted(config.STORAGE.glob("*.md")):
        caminho = str(arq.relative_to(config.BASE))
        if caminho in existentes:
            continue
        titulo = ""
        try:
            for linha in arq.read_text(encoding="utf-8").splitlines():
                if linha.startswith("# "):
                    titulo = linha[2:].strip()
                    break
        except OSError:
            continue
        con.execute(
            "INSERT INTO obras(titulo,caminho,criado_em) VALUES(?,?,?)",
            (titulo or arq.stem, caminho, time.time()))
        novas += 1
    con.commit()
    return novas


def fonte_id(con, nome):
    row = con.execute("SELECT id FROM fontes WHERE nome=?",
                      (nome,)).fetchone()
    return row["id"] if row else None


def fontes_devidas(con):
    """Fontes cuja última coleta já passou do intervalo."""
    agora = time.time()
    rows = con.execute(
        "SELECT * FROM fontes WHERE ativa=1").fetchall()
    return [r for r in rows
            if agora - (r["ultimo_run"] or 0)
            >= r["intervalo_min"] * 60]


def marcar_run(con, fonte):
    con.execute("UPDATE fontes SET ultimo_run=? WHERE id=?",
                (time.time(), fonte["id"]))
    con.commit()


_DOI_RE = re.compile(r"10\.\d{4,9}/[^\s\"'<>]+", re.I)


def doi_normalizar(texto):
    """Extrai DOI de URL, payload ou texto livre. None se não houver."""
    if not texto:
        return ""
    m = _DOI_RE.search(str(texto))
    if not m:
        return ""
    doi = m.group(0).strip().rstrip(".,;)").lower()
    return doi


def doi_existe(con, doi):
    if not doi:
        return False
    row = con.execute(
        "SELECT 1 FROM descobertas WHERE doi=? LIMIT 1",
        (doi,)).fetchone()
    return row is not None


def url_ja_existe(con, url_hash):
    return bool(con.execute(
        "SELECT 1 FROM descobertas WHERE url_hash=?",
        (url_hash,)).fetchone())


def inserir_descoberta(con, **kw):
    kw.setdefault("criado_em", time.time())
    cols = ",".join(kw)
    ph = ",".join("?" for _ in kw)
    cur = con.execute(
        f"INSERT OR IGNORE INTO descobertas({cols}) VALUES({ph})",
        tuple(kw.values()))
    # OR IGNORE devolve lastrowid velho na duplicata: rowcount é a verdade
    return cur.lastrowid if cur.rowcount else 0


def pendentes_digest(con, limite=10, incluir_lidos=False):
    """O que vai pro Telegram.

    Com sintetizador ativo, só o que ele aprovou ('avaliado') —
    é o funil que o dono pediu: coletar, ler, triar, e só então
    avisar. Sem LLM, o 'lido' que passou do limiar entra direto,
    senão o acervo local nunca fala.
    """
    status = "d.status='avaliado'"
    if incluir_lidos:
        status = "(d.status='avaliado' OR d.status='lido')"
    rows = con.execute(
        "SELECT d.*, f.nome AS fonte_nome, f.credibilidade, f.tipo "
        "AS fonte_tipo, t.titulo AS tese_titulo FROM descobertas d "
        "JOIN fontes f ON f.id=d.fonte_id "
        "LEFT JOIN teses t ON t.id=d.tese_id "
        "WHERE " + status + " AND d.score>=? "
        "ORDER BY d.score DESC LIMIT ?",
        (config.LIMIAR, limite)).fetchall()
    return [dict(r) for r in rows]


def pendentes_sintese(con):
    """Quantas descobertas lidas esperam triagem."""
    return con.execute(
        "SELECT COUNT(*) FROM descobertas "
        "WHERE status IN ('novo','lido')").fetchone()[0]


def marcar_lido(con, descoberta_id, texto, tmp_path, score,
                relevancia, motivo=""):
    """Guarda o texto extraído e o score recalculado SOBRE ele."""
    con.execute(
        "UPDATE descobertas SET texto=?, tmp_path=?, lido_em=?, "
        "score=?, relevancia=?, motivo=?, status='lido' WHERE id=?",
        (texto, str(tmp_path or ""), time.time(), int(score),
         relevancia or "", motivo or "", descoberta_id))
    con.commit()


def marcar_sem_leitura(con, descoberta_id, motivo):
    """Não deu pra ler (paywall, PDF ilegível): guarda o porquê e
    deixa fora do digest — título sozinho não é prova."""
    con.execute(
        "UPDATE descobertas SET status='sem_leitura', motivo=? "
        "WHERE id=?", (motivo or "", descoberta_id))
    con.commit()


def descartar(con, descoberta_id, motivo=""):
    con.execute(
        "UPDATE descobertas SET status='descartado', motivo=? "
        "WHERE id=?", (motivo or "descartado pelo dono",
                       descoberta_id))
    con.commit()


def rascunhar(con, descoberta_id, motivo=""):
    """Rascunho: some o corpo, fica só a ficha de despacho —
    título, DOI/URL, hash. Serve pra não voltar e não duplicar."""
    row = con.execute("SELECT * FROM descobertas WHERE id=?",
                      (descoberta_id,)).fetchone()
    if not row:
        return False
    payload = {}
    try:
        payload = json.loads(row["payload"] or "{}")
    except Exception:
        payload = {}
    doi = (payload.get("doi") or payload.get("DOI")
           or row["url"] or "")
    con.execute(
        "INSERT OR IGNORE INTO despacho(descoberta_id, url_hash, "
        "titulo, doi, url, fonte, motivo, criado_em) "
        "VALUES(?,?,?,?,?,?,?,?)",
        (descoberta_id, row["url_hash"], row["titulo"] or "",
         str(doi), row["url"] or "",
         str(payload.get("fonte_gdelt") or ""),
         motivo or "rascunho do dono", time.time()))
    con.execute(
        "UPDATE descobertas SET status='rascunho', texto='', "
        "tmp_path='', motivo=? WHERE id=?",
        (motivo or "rascunho do dono", descoberta_id))
    con.commit()
    return True


def marcar_notificado(con, ids):
    if not ids:
        return
    marks = ",".join("?" for _ in ids)
    con.execute(
        f"UPDATE descobertas SET status='notificado' "
        f"WHERE id IN ({marks})", tuple(ids))
    con.commit()


def arquivar(con, descoberta_id, caminho):
    con.execute(
        "UPDATE descobertas SET arquivado_path=?, status='arquivado' "
        "WHERE id=?", (str(caminho), descoberta_id))
    con.commit()


def buscar(con, termo, limite=10):
    rows = con.execute(
        "SELECT d.*, f.nome AS fonte_nome FROM descobertas d "
        "JOIN fontes f ON f.id=d.fonte_id "
        "WHERE d.rowid IN (SELECT rowid FROM desc_fts "
        "WHERE desc_fts MATCH ?) LIMIT ?",
        (termo, limite)).fetchall()
    return [dict(r) for r in rows]


def stats(con):
    return {
        "descobertas": con.execute(
            "SELECT COUNT(*) c FROM descobertas").fetchone()["c"],
        "notificadas": con.execute(
            "SELECT COUNT(*) c FROM descobertas "
            "WHERE status IN ('notificado','arquivado')").fetchone()["c"],
        "fontes": con.execute(
            "SELECT COUNT(*) c FROM fontes WHERE ativa=1"
        ).fetchone()["c"],
    }

def obras(con):
    rows = con.execute("SELECT * FROM obras ORDER BY id").fetchall()
    return [dict(r) for r in rows]


def obra_resumo_prompt(con, limite=6):
    """Contexto dos artigos do doutor pro prompt do agente:
    título + seção + primeira linha de cada seção."""
    partes = []
    for o in obras(con)[:limite]:
        secoes = json.loads(o["secoes"] or "[]")
        partes.append(f"ARTIGO: {o['titulo']}"
                      + (f" (DOI {o['doi']})" if o["doi"] else ""))
        for s in secoes[:14]:
            partes.append(f"  - {s}")
    return chr(10).join(partes)



# ---------- sintetizador: parágrafos, catálogos, vínculos ----------

def sincronizar_paragrafos(con, obra_id, paragrafos):
    """Substitui o snapshot de parágrafos de uma obra.

    Vínculos não podem morrer no re-sync: o catálogo pode ser
    aprovado dias depois do boot que regerou os ids. Remapeia
    paragrafo_id pelo par (numero, secao) — estável entre
    snapshots — antes de apagar os parágrafos velhos."""
    velhos = {r["id"]: (r["numero"], r["secao"]) for r in con.execute(
        "SELECT id,numero,secao FROM paragrafos WHERE obra_id=?",
        (obra_id,)).fetchall()}
    con.execute("DELETE FROM paragrafos WHERE obra_id=?", (obra_id,))
    agora = time.time()
    novo_id = {}
    for i, pg in enumerate(paragrafos):
        cur = con.execute(
            "INSERT INTO paragrafos(obra_id,numero,secao,ordem,texto,"
            "resumo,criado_em) VALUES(?,?,?,?,?,?,?)",
            (obra_id, pg["numero"], pg["secao"], i,
             pg["texto"], pg.get("resumo", ""), agora))
        novo_id[(pg["numero"], pg["secao"])] = cur.lastrowid
    for pid_velho, chave in velhos.items():
        pid_novo = novo_id.get(chave)
        if pid_novo:
            con.execute(
                "UPDATE vinculos SET paragrafo_id=? WHERE paragrafo_id=?",
                (pid_novo, pid_velho))
    con.execute("INSERT INTO par_fts(par_fts) VALUES('rebuild')")
    con.commit()


def paragrafos(con, obra_id=None):
    if obra_id:
        rows = con.execute(
            "SELECT * FROM paragrafos WHERE obra_id=? ORDER BY ordem",
            (obra_id,)).fetchall()
    else:
        rows = con.execute(
            "SELECT p.*, o.titulo AS obra_titulo FROM paragrafos p "
            "JOIN obras o ON o.id=p.obra_id ORDER BY p.ordem"
        ).fetchall()
    return [dict(r) for r in rows]


def catalogo_aberto(con):
    row = con.execute(
        "SELECT * FROM catalogos WHERE status='aberto' "
        "ORDER BY id DESC LIMIT 1").fetchone()
    return dict(row) if row else None


def catalogo_criar(con):
    cur = con.execute(
        "INSERT INTO catalogos(status,criado_em) VALUES('aberto',?)",
        (time.time(),))
    con.commit()
    return cur.lastrowid


def catalogo_id(con, cid):
    row = con.execute("SELECT * FROM catalogos WHERE id=?",
                      (cid,)).fetchone()
    return dict(row) if row else None


def catalogo_vinculos(con, cid):
    rows = con.execute(
        "SELECT v.*, d.titulo AS doc_titulo, d.url, d.fonte_id, "
        "p.numero AS par_numero, p.secao AS par_secao, "
        "p.texto AS par_texto, o.titulo AS obra_titulo "
        "FROM vinculos v "
        "JOIN descobertas d ON d.id=v.descoberta_id "
        "LEFT JOIN paragrafos p ON p.id=v.paragrafo_id "
        "LEFT JOIN obras o ON o.id=p.obra_id "
        "WHERE v.catalogo_id=? ORDER BY v.id", (cid,)).fetchall()
    return [dict(r) for r in rows]


def catalogo_contagem(con, cid):
    row = con.execute(
        "SELECT COUNT(*) total, "
        "SUM(CASE WHEN v.papel='descarta' THEN 1 ELSE 0 END) descarta "
        "FROM vinculos v WHERE v.catalogo_id=?", (cid,)).fetchone()
    return {"total": row["total"] or 0,
            "descarta": row["descarta"] or 0}


def vinculo_inserir(con, catalogo_id, descoberta_id, paragrafo_id,
                    papel, justificativa, mecanismo="", classe="",
                    trecho=""):
    con.execute(
        "INSERT INTO vinculos(catalogo_id,descoberta_id,paragrafo_id,"
        "papel,mecanismo,classe,trecho,justificativa,criado_em) "
        "VALUES(?,?,?,?,?,?,?,?,?)",
        (catalogo_id, descoberta_id, paragrafo_id, papel,
         mecanismo, classe, trecho, justificativa, time.time()))


def descoberta_marcar(con, did, status, motivo=""):
    con.execute(
        "UPDATE descobertas SET status=?, motivo=? WHERE id=?",
        (status, motivo, did))


def sementes_snowball(con, limite, validade_dias):
    """Descobertas validadas que ainda não puxaram citações —
    as melhores primeiro. Depois de `validade_dias` a semente
    volta pra fila: citante novo aparece com o tempo."""
    corte = time.time() - validade_dias * 86400
    rows = con.execute(
        "SELECT id, titulo, url FROM descobertas "
        "WHERE status='avaliado' AND COALESCE(snowball_em, 0) <= ? "
        "ORDER BY COALESCE(snowball_em, 0) ASC, score DESC, id DESC "
        "LIMIT ?", (corte, limite)).fetchall()
    return [dict(r) for r in rows]


def snowball_marcar(con, ids):
    if not ids:
        return
    con.executemany(
        "UPDATE descobertas SET snowball_em=? WHERE id=?",
        [(time.time(), i) for i in ids])
    con.commit()


def descobertas_pendentes_sintese(con, limite):
    rows = con.execute(
        "SELECT d.*, f.nome AS fonte_nome, f.credibilidade "
        "FROM descobertas d JOIN fontes f ON f.id=d.fonte_id "
        "WHERE d.status IN ('novo','lido') "
        "ORDER BY d.score DESC LIMIT ?",
        (limite,)).fetchall()
    return [dict(r) for r in rows]


def catalogo_atualizar_contadores(con, cid, avaliados, servem,
                                  descartados):
    con.execute(
        "UPDATE catalogos SET itens_avaliados=itens_avaliados+?, "
        "servem=servem+?, descartados=descartados+? WHERE id=?",
        (avaliados, servem, descartados, cid))
    con.commit()


def catalogo_fechar(con, cid, resumo=""):
    con.execute(
        "UPDATE catalogos SET status='aguardando', fechado_em=?, "
        "resumo=? WHERE id=?", (time.time(), resumo, cid))
    con.commit()


def paragrafos_candidatos(con, termos, limite=6):
    """Top parágrafos por match FTS dos termos da descoberta.
    Devolve rows com obra_titulo pra montar o prompt."""
    if not termos:
        return []
    q = " OR ".join(termos[:10])
    rows = con.execute(
        "SELECT p.*, o.titulo AS obra_titulo FROM par_fts f "
        "JOIN paragrafos p ON p.id=f.rowid "
        "JOIN obras o ON o.id=p.obra_id "
        "WHERE par_fts MATCH ? ORDER BY rank LIMIT ?",
        (q, limite)).fetchall()
    return [dict(r) for r in rows]
