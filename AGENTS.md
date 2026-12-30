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
  validadas, via OpenAlex), `repos.py` (Semantic Scholar,
  OpenAIRE, Open Library), `base.py`
- `dc/vocabulario.py` — lê os artigos e monta o vocabulário de
  busca: palavras-chave e títulos de seção sempre; com LLM, também
  caso concreto, conceito operacional e limite admitido (cache por
  conteúdo do artigo)
- `dc/llm.py` — chamada única de LLM (OpenAI-compatível)
- `dc/entidades.py` — nomes próprios que a tese cita (Barbacena, FEB)
- `dc/paragrafos.py` — quebra os artigos em parágrafos numerados
- `dc/agente.py` — score 0-100: LLM se configurado, senão heurística
  por conceitos da tese
- `dc/telegram.py` — digest com botão "Arquivar" + /buscar /stats
- `dc/arquivo.py` — download sob comando (botão Arquivar)
- `storage/doc-<id>/` — snapshots arquivados
- `tests/test_smoke.py` — smoke sem rede (precisa pytest ou rodar na mão)

## O funil (a ordem importa)

```
coleta -> leitura (texto, sem token) -> síntese (triagem + mapa)
       -> digest no Telegram -> Arquivar | Rascunho | Descartar
```

- `dc/leitura.py` baixa o candidato e extrai o texto ANTES de
  avisar o dono. Pontua-se o texto, não o título.
- `main._coletar` lê até `LEITURA_MAX_CICLO` por ciclo, só o que
  passou de `LEITURA_MIN_SCORE`. Paywall/PDF -> `sem_leitura`.
- Logo depois de coletar, o worker roda `sintese.rodar` — o
  Telegram só recebe o que a triagem aprovou (`avaliado`). Sem
  LLM, o `lido` acima do limiar entra direto.
- Decisão do dono: `arc:` promove o arquivo já baixado (não
  baixa de novo), `rsc:` apaga o corpo e guarda ficha em
  `despacho` (título, DOI/URL, hash), `des:` apaga e mantém o
  hash pra nunca voltar.

## Como a tese entra no motor

`storage/*.md` -> `obras` (db.sincronizar_obras) -> `paragrafos`
(paragrafos.sincronizar) -> nomes próprios (entidades) e vocabulário
(vocabulario) -> consulta dos coletores. Roda no boot (`main._ler_tese`)
e a cada ciclo. Sem essa cadeia o motor busca pelo seed do config, que
é lista digitada — e lista digitada não é leitura da tese.

## Regras

- Consulta de coletor NÃO é lista fixa: sai de `vocabulario`
  (palavras-chave e seções) e `entidades` (nomes citados). O seed de
  `config` só vale enquanto o acervo não foi lido.
- Conector novo = função `coletar(fonte, con)` em `dc/coleta/` +
  registro em `main._carregar_conectores` + linha em `FONTES_INICIAIS`.
- Descoberta sem URL não entra; dedup por `url_hash` (sem tracking).
- O agente procura evidência CONTRA a tese também — nunca só a favor.
- Notificação é só o que passa do `LIMIAR_RELEVANCIA`.
