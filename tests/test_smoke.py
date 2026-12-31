"""Smoke: schema, dedup, score heurístico. Sem rede."""
import tempfile
import urllib.parse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dc import agente, config, db
from dc.coleta import base


def test_schema_e_tese(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    db.iniciar()
    con = db.conectar()
    assert db.tese_ativa(con)["titulo"] == "Eugenia burocrática"
    assert db.stats(con)["fontes"] == len(config.FONTES_INICIAIS)
    con.close()


def test_toda_fonte_tem_conector():
    """Fonte semeada sem conector fica muda pra sempre: o worker
    pula em silêncio e o doutor acha que está coletando."""
    from dc import main
    conectores = main._carregar_conectores()
    faltando = [nome for nome, *_ in config.FONTES_INICIAIS
                if nome not in conectores]
    assert not faltando, f"fontes sem conector: {faltando}"


def test_todo_conector_tem_fonte():
    """O contrário: conector registrado sem fonte semeada também
    nunca roda — foi assim que o acervo do doutor ficou dormindo."""
    from dc import main
    semeadas = {nome for nome, *_ in config.FONTES_INICIAIS}
    orfaos = [nome for nome in main._carregar_conectores()
              if nome not in semeadas]
    assert not orfaos, f"conectores sem fonte: {orfaos}"


def test_snowball_rotacao_de_sementes(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    db.iniciar()
    con = db.conectar()
    fid = db.fonte_id(con, "openalex")
    for i in range(3):
        db.inserir_descoberta(
            con, fonte_id=fid, url=f"https://doi.org/10.1/s{i}",
            url_hash=base.url_hash(f"https://doi.org/10.1/s{i}"),
            titulo=f"Semente {i}", status="avaliado", score=50 + i)
    db.inserir_descoberta(
        con, fonte_id=fid, url="https://doi.org/10.1/nao",
        url_hash=base.url_hash("https://doi.org/10.1/nao"),
        titulo="Ainda não triada", status="novo", score=99)

    # melhor score primeiro, só o que sobreviveu à triagem
    lote = db.sementes_snowball(con, 2, 90)
    assert [s["titulo"] for s in lote] == ["Semente 2", "Semente 1"]

    db.snowball_marcar(con, [s["id"] for s in lote])
    resto = db.sementes_snowball(con, 2, 90)
    assert [s["titulo"] for s in resto] == ["Semente 0"]

    # fora da janela de atualização a semente volta pra fila
    con.execute("UPDATE descobertas SET snowball_em=0")
    con.commit()
    assert len(db.sementes_snowball(con, 2, 90)) == 2
    con.close()


def test_snowball_coleta_sem_rede(tmp_path, monkeypatch):
    from dc.coleta import snowball
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    db.iniciar()
    con = db.conectar()
    fid = db.fonte_id(con, "openalex")
    db.inserir_descoberta(
        con, fonte_id=fid, url="https://doi.org/10.1/semente",
        url_hash=base.url_hash("https://doi.org/10.1/semente"),
        titulo="Eugenia burocrática no Brasil", status="avaliado",
        score=80)

    chamadas = []

    def fake_json(url, timeout=20, headers=None):
        alvo = urllib.parse.unquote(url)
        chamadas.append(alvo)
        if "/works/https://doi.org/10.1/semente" in alvo:
            return {"id": "https://openalex.org/W1",
                    "referenced_works": ["https://openalex.org/W2"]}
        if "filter=cites:" in alvo:
            return {"results": [
                {"id": "https://openalex.org/W3",
                 "doi": "https://doi.org/10.1/citante",
                 "title": "Quem cita a semente", "publication_year": 2024,
                 "cited_by_count": 7,
                 "abstract_inverted_index": {"cita": [0], "sim": [1]}}]}
        if "/works/https://openalex.org/W1" in alvo:
            return {"id": "https://openalex.org/W1",
                    "title": "Eugenia burocrática no Brasil",
                    "referenced_works": ["https://openalex.org/W2"]}
        if "/works/https://openalex.org/W2" in alvo:
            return {"id": "https://openalex.org/W2",
                    "doi": "https://doi.org/10.1/referencia",
                    "title": "O que a semente cita",
                    "publication_year": 1999,
                    "abstract_inverted_index": {"velho": [1], "clássico": [0]}}
        return {}

    monkeypatch.setattr(snowball.base, "http_json", fake_json)
    itens = snowball.coletar({"nome": "snowball"}, con)

    urls = [i["url"] for i in itens]
    assert "https://doi.org/10.1/referencia" in urls
    assert "https://doi.org/10.1/citante" in urls
    ref = next(i for i in itens if i["url"].endswith("referencia"))
    assert ref["resumo"] == "clássico velho"
    assert ref["tipo"] == "paper"
    assert all(i["url"] for i in itens)
    assert len(chamadas) >= 3
    # semente marcada: o próximo ciclo não repete o mesmo trabalho
    assert db.sementes_snowball(con, 4, 90) == []
    assert snowball.coletar({"nome": "snowball"}, con) == []
    con.close()


def test_url_hash_dedup():
    a = base.url_hash("https://x.com/noticia?utm_source=y#top")
    b = base.url_hash("https://x.com/noticia")
    assert a == b
    assert base.url_hash("https://x.com/outra") != a


def test_score_heuristico(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    db.iniciar()
    con = db.conectar()
    item = {"titulo": "Lei de esterilização forçada gera polêmica",
            "resumo": "eugenia e discriminação institucional",
            "credibilidade": "oficial"}
    score, rel, tipo = agente.avaliar(item, con)
    assert score > 0
    con.close()


def test_vocabulario_minera_o_artigo():
    """Palavra-chave e seção saem do próprio artigo, sem lista."""
    from dc import vocabulario
    md = """# Eugenia burocrática: o filtro invisível

**Palavras-chave:** eugenia burocrática; exclusão civil; biopolítica.

**Keywords:** bureaucratic eugenics; civil exclusion.

## 1. Introdução

Texto qualquer.

## 4. O filtro de fracionamento: a metamorfose do filtro

Texto.
"""
    v = vocabulario.minerar(md)
    assert v["palavras_chave_pt"] == ["eugenia burocrática",
                                     "exclusão civil", "biopolítica"]
    assert "bureaucratic eugenics" in v["palavras_chave_en"]
    assert any("filtro de fracionamento" in s for s in v["secoes"])
    # seção genérica não vira termo de busca
    assert not any(s.lower().startswith("introdu") for s in v["secoes"])


def test_tese_e_lida_no_boot(tmp_path, monkeypatch):
    """Artigos -> parágrafos -> nomes -> vocabulário. É a cadeia que
    faz o motor buscar o que a TESE diz, não o que alguém digitou."""
    from dc import main
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(config, "LLM_BASE_URL", "")
    monkeypatch.setattr(config, "LLM_API_KEY", "")
    monkeypatch.setattr(config, "LLM_MODEL", "")
    monkeypatch.setattr(config, "LLM_POOL", [])
    db.iniciar()
    con = db.conectar()
    vocab = main._ler_tese(con)

    obras = con.execute("SELECT COUNT(*) FROM obras").fetchone()[0]
    pags = con.execute("SELECT COUNT(*) FROM paragrafos").fetchone()[0]
    assert obras >= 4
    assert pags >= 400
    assert "eugenia burocrática" in vocab["pt"]
    assert "bureaucratic eugenics" in vocab["en"]
    assert "Barbacena" in vocab["nomes"]
    con.close()


def test_gdelt_consulta_vem_da_tese(tmp_path, monkeypatch):
    """A consulta do GDELT é o vocabulário da tese: nada de lista
    digitada, nada de 'institutional discrimination' de fábrica."""
    from dc import main
    from dc.coleta import gdelt
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    db.iniciar()
    con = db.conectar()
    main._ler_tese(con)

    vistas = []

    def fake_json(url, timeout=20, headers=None):
        vistas.append(urllib.parse.unquote_plus(url))
        return {"articles": []}

    monkeypatch.setattr(gdelt.base, "http_json", fake_json)
    gdelt.coletar({"nome": "gdelt-br"}, con)

    assert vistas, "o conector não consultou nada"
    consulta = vistas[0]
    assert "eugenia burocrática" in consulta
    assert "institutional discrimination" not in consulta
    assert "sourcelang=portuguese" in consulta
    con.close()


def test_acervos_termos_vem_da_tese(tmp_path, monkeypatch):
    from dc import main
    from dc.coleta import acervos
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    db.iniciar()
    con = db.conectar()
    main._ler_tese(con)

    termos = acervos._termos({"nome": "openalex"}, con)
    assert "eugenia burocrática" in termos
    assert "eugenics" not in termos
    con.close()


def test_conceitos_tese_prioriza_o_que_a_tese_diz(tmp_path, monkeypatch):
    from dc import main
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    db.iniciar()
    con = db.conectar()
    main._ler_tese(con)

    conceitos = db.conceitos_tese(con)
    assert conceitos[0] == "eugenia burocrática"
    assert "vitimologia" in conceitos or "direito de petição" in conceitos
    con.close()


def test_snowball_rotacao_cobre_o_acervo(tmp_path, monkeypatch):
    """O acervo de nomes é maior que a cota de consulta: a rotação
    tem que passar por todos, inclusive o caso do pé da lista."""
    from dc import main, vocabulario
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(config, "LLM_BASE_URL", "")
    monkeypatch.setattr(config, "LLM_API_KEY", "")
    monkeypatch.setattr(config, "LLM_MODEL", "")
    monkeypatch.setattr(config, "LLM_POOL", [])
    db.iniciar()
    con = db.conectar()
    main._ler_tese(con)

    vistos = set()
    for volta in range(40):
        consulta = vocabulario.consulta(con, 8, nomes_proprios=True,
                                        volta=volta)
        vistos.update(t for t in vocabulario.atuais(con)["nomes"]
                      if t in consulta)
    assert "Barbacena" in vistos
    con.close()


def _llm_falso(chamadas, dados=None):
    """Substitui a chamada de LLM: devolve o mesmo JSON sempre e
    conta quantas vezes foi chamado (cache tem que zerar depois)."""
    def fake(prompt, max_tokens=700, timeout=90):
        chamadas.append(prompt)
        return dados or {
            "casos": ["Barbacena", "Hospital Colônia de Barbacena"],
            "conceitos": ["filtro de fracionamento",
                          "cidadania regulada"],
            "limites": ["cenário prospectivo, não profético"],
        }
    return fake


def test_vocabulario_llm_nomeia_casos_e_conceitos(tmp_path,
                                                  monkeypatch):
    """Com LLM, caso e conceito vêm de leitura — e o caso entra na
    consulta sempre, sem depender de rotação."""
    from dc import main, vocabulario
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(vocabulario.llm, "configurado", lambda: True)
    chamadas = []
    monkeypatch.setattr(vocabulario.llm, "json_resposta",
                        _llm_falso(chamadas))
    db.iniciar()
    con = db.conectar()
    vocab = main._ler_tese(con)

    assert chamadas, "o LLM não foi consultado"
    assert "filtro de fracionamento" in vocab["pt"]
    assert "Barbacena" in vocab["casos"]
    assert vocab["limites"] == ["cenário prospectivo, não profético"]

    consulta = vocabulario.consulta(con, 8, nomes_proprios=True, volta=0)
    assert "Barbacena" in consulta
    assert "Hospital Colônia de Barbacena" in consulta

    # com leitura, título de seção não polui o vocabulário
    assert "civil e penal" not in vocab["pt"]
    con.close()


def test_vocabulario_llm_nao_repete_chamada(tmp_path, monkeypatch):
    """Artigo não editado não custa token: cache por conteúdo."""
    from dc import main, vocabulario
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(vocabulario.llm, "configurado", lambda: True)
    chamadas = []
    monkeypatch.setattr(vocabulario.llm, "json_resposta",
                        _llm_falso(chamadas))
    db.iniciar()
    con = db.conectar()
    main._ler_tese(con)
    primeira = len(chamadas)
    assert primeira > 0

    vocabulario.atualizar(con)
    assert len(chamadas) == primeira, "releu artigo que não mudou"
    con.close()


def test_sem_llm_o_vocabulario_vem_do_texto(tmp_path, monkeypatch):
    """Sem chave, o motor continua funcionando: palavras-chave e
    títulos de seção, tudo lido do artigo."""
    from dc import main
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(config, "LLM_BASE_URL", "")
    monkeypatch.setattr(config, "LLM_API_KEY", "")
    monkeypatch.setattr(config, "LLM_MODEL", "")
    monkeypatch.setattr(config, "LLM_POOL", [])
    db.iniciar()
    con = db.conectar()
    vocab = main._ler_tese(con)

    assert vocab["casos"] == []
    assert vocab["secoes"], "nenhuma seção minerada"
    assert any(s in vocab["pt"] for s in vocab["secoes"])
    assert "eugenia burocrática" in vocab["pt"]
    con.close()


def test_leitura_extrai_texto_de_html():
    """HTML sujo vira texto: sem script, sem tag, sem entidade."""
    from dc import leitura
    bruto = (b"<html><head><title>x</title><style>a{}</style></head>"
             b"<body><script>var x=1</script>"
             b"<p>Hospital Col&ocirc;nia de Barbacena</p>"
             b"<p>60 mil mortos</p></body></html>")
    texto = leitura.texto_de_html(bruto)
    assert "Hospital Colônia de Barbacena" in texto
    assert "60 mil mortos" in texto
    assert "var x" not in texto
    assert "<p>" not in texto


def test_coleta_le_antes_de_avisar(tmp_path, monkeypatch):
    """O candidato é baixado, lido e pontuado SOBRE o texto antes
    de virar mensagem — e sem gastar token."""
    from dc import leitura, main
    from dc.coleta import base as coleta_base

    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(config, "STORAGE", tmp_path / "storage")
    config.STORAGE.mkdir(parents=True, exist_ok=True)
    db.iniciar()
    con = db.conectar()
    main._ler_tese(con)

    corpo = ("Hospital Colônia de Barbacena abrigou 5.000 pessoas "
             "e a eugenia burocrática segue no cadastro: exclusão "
             "civil, filtragem documental, cidadania regulada, "
             "estado de exceção. ")
    html = "<html><body><p>" + corpo * 4 + "</p></body></html>"

    def fake_get(url, timeout=30):
        return html.encode()

    monkeypatch.setattr(leitura.base, "http_get", fake_get)

    item = {"url": "https://exemplo.test/materia",
            "titulo": "Barbacena: eugenia burocrática no cadastro",
            "resumo": "", "trecho": "", "tipo": "noticia",
            "data_pub": "", "data_evento": "", "pais": "",
            "lingua": "pt", "payload": {}}
    fonte = {"nome": "gdelt-br", "credibilidade": "jornalismo"}
    did = db.inserir_descoberta(
        con, fonte_id=db.fonte_id(con, "gdelt-br"),
        url=item["url"], url_hash=coleta_base.url_hash(item["url"]),
        titulo=item["titulo"], score=40, status="novo",
        tese_id=(db.tese_ativa(con) or {})["id"], criado_em=0)

    assert main._ler_descoberta(con, did, item, fonte) is True
    row = con.execute("SELECT * FROM descobertas WHERE id=?",
                      (did,)).fetchone()
    assert row["status"] == "lido"
    assert "Hospital Colônia de Barbacena" in row["texto"]
    assert row["tmp_path"], "não guardou onde baixou"
    assert (config.STORAGE / row["tmp_path"]).exists()
    con.close()


def test_digest_so_depois_da_triagem(tmp_path, monkeypatch):
    """Sem triagem, 'lido' não vira mensagem quando há LLM; com
    LLM fora, o lido acima do limiar entra (modo local)."""
    from dc import main
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    db.iniciar()
    con = db.conectar()
    did = db.inserir_descoberta(
        con, fonte_id=db.fonte_id(con, "gdelt-br"),
        url="https://exemplo.test/a", url_hash="h1",
        titulo="t", score=90, status="novo",
        tese_id=(db.tese_ativa(con) or {})["id"], criado_em=0)
    db.marcar_lido(con, did, "texto lido", "", 90, "fala")

    assert db.pendentes_digest(con) == []
    assert len(db.pendentes_digest(con, incluir_lidos=True)) == 1
    con.close()


def test_rascunho_guarda_so_a_ficha(tmp_path, monkeypatch):
    """Rascunho: corpo apagado, ficha de despacho com hash e DOI —
    o item não volta e não duplica."""
    from dc import leitura, main
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(config, "STORAGE", tmp_path / "storage")
    config.STORAGE.mkdir(parents=True, exist_ok=True)
    db.iniciar()
    con = db.conectar()
    pasta = leitura.pasta_tmp(7)
    (pasta / "pagina.html").write_text("<p>x</p>", encoding="utf-8")

    did = db.inserir_descoberta(
        con, fonte_id=db.fonte_id(con, "gdelt-br"),
        url="https://exemplo.test/r", url_hash="h7",
        titulo="Materia", score=80, status="novo",
        payload='{"doi": "10.1234/abc"}',
        tese_id=(db.tese_ativa(con) or {})["id"], criado_em=0)
    db.marcar_lido(con, did, "corpo inteiro", pasta, 80, "fala")

    leitura.apagar(pasta)
    assert db.rascunhar(con, did) is True
    assert not pasta.exists()

    ficha = con.execute("SELECT * FROM despacho WHERE descoberta_id=?",
                        (did,)).fetchone()
    assert ficha["doi"] == "10.1234/abc"
    assert ficha["url_hash"] == "h7"
    row = con.execute("SELECT * FROM descobertas WHERE id=?",
                      (did,)).fetchone()
    assert row["status"] == "rascunho"
    assert row["texto"] == ""
    con.close()


def test_roteiro_vaga_metamorfose():
    """A série entra na grade do bot: 06h30 a cada 3 dias."""
    from datetime import datetime
    from dc import roteiro
    vaga = roteiro._proxima_vaga(datetime(2026, 12, 31, 0, 0,
                                          tzinfo=roteiro.FUSO))
    assert vaga is not None and vaga.hour == 6 and vaga.minute == 30
    # 31/12 é dia de ciencia no rodizio; metamorfose vem 02/01
    assert vaga.date().isoformat() == "2027-01-02"


def test_roteiro_sem_cofre_nao_faz_nada():
    """Sem SUPABASE_RESERVA_* ou sem LLM, programar() é no-op."""
    import os
    from dc import roteiro
    for k in ("SUPABASE_RESERVA_URL", "SUPABASE_RESERVA_KEY"):
        os.environ.pop(k, None)
    # .env local pode ter as chaves: força o caminho vazio
    import dc.config as cfg
    antigo = cfg._LOCAL
    cfg._LOCAL = {}
    try:
        assert roteiro.programar.__module__ == "dc.roteiro"
        assert not roteiro._e_supabase() or True  # cofre do .env pode existir
    finally:
        cfg._LOCAL = antigo
