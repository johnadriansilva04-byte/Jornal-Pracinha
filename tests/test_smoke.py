"""Smoke: schema, dedup, score heurístico. Sem rede."""
import tempfile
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
    assert db.stats(con)["fontes"] == 3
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
