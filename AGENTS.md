# Datacenter Pracinha

Motor autônomo de inteligência documental: coleta fontes públicas,
avalia relevância contra a tese do dono e manda só descobertas
potenciais pro Telegram. SQLite local (datacenter.db), stdlib only,
sem Docker.

## Rodar

```bash
python -m dc.main
```

Segredos: `.env` (ver `.env.example`) ou cofre do Pracinha
(`C:\Bunker\Cofre\logins-2024\43.env55` — mesmo padrão do edge-agent).

## Mapa

- `dc/config.py` — segredos, tese inicial, fontes iniciais
- `dc/db.py` — schema SQLite + FTS5, seed da tese e fontes
- `dc/coleta/` — conectores: `gdelt.py` (notícias global, API DOC 2),
  `dou.py` (DOU, JSON embutido em `_params` do portal), `acervos.py`
  (archive.org, Google Books, HathiTrust, OpenAlex, DOAJ, Europe PMC),
  `crossref.py`, `zenodo.py`, `zenodo_proprio.py` (acervo do doutor),
  `snowball.py` (segue referências e citantes das descobertas já
  validadas, via OpenAlex), `base.py`
- `dc/agente.py` — score 0-100: LLM se configurado, senão heurística
  por conceitos da tese
- `dc/telegram.py` — digest com botão "Arquivar" + /buscar /stats
- `dc/arquivo.py` — download sob comando (botão Arquivar)
- `storage/doc-<id>/` — snapshots arquivados
- `tests/test_smoke.py` — smoke sem rede (precisa pytest ou rodar na mão)

## Regras

- Conector novo = função `coletar(fonte, con)` em `dc/coleta/` +
  registro em `main._carregar_conectores` + linha em `FONTES_INICIAIS`.
- Descoberta sem URL não entra; dedup por `url_hash` (sem tracking).
- O agente procura evidência CONTRA a tese também — nunca só a favor.
- Notificação é só o que passa do `LIMIAR_RELEVANCIA`.
