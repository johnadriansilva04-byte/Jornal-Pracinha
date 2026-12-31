"""Configuração do Datacenter: segredos do .env + cofre do Pracinha.

Sem dependência externa: stdlib only. Segredo que falta fecha a
porta devagar — sem token do Telegram o worker sobe mas não avisa.
"""
import os
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
STORAGE = BASE / "storage"
DB_PATH = BASE / "datacenter.db"
ENV_FILE = BASE / ".env"
COFRE_BOT = Path(r"C:\Bunker\Cofre\logins-2024\43.env55")

TESE_INICIAL = {
    "titulo": "Eugenia burocrática",
    "enunciado": (
        "A metamorfose da eugenia tradicional para formas modernas de "
        "exclusão institucional, denominadas nesta pesquisa como "
        "eugenia burocrática."
    ),
    "conceitos": [
        "eugenia burocrática", "filtro de fracionamento",
        "exclusão institucional", "exclusão civil", "eugenia",
        "segregação", "discriminação institucional",
        "controle populacional", "legislação restritiva",
        "política de exclusão", "mecanismos de neutralização",
        "neutralização da defesa", "vitimização secundária",
        "vitimologia", "violência institucional",
        "fracionamento de demandas", "omissão estatal",
        "ônus probatório", "transferência do ônus da prova",
        "estado de exceção", "biopolítica", "acesso à justiça",
        "direito de petição", "pessoa com deficiência",
        "Defensoria Pública", "escravidão moderna",
        "filtragem administrativa", "captura interpretativa",
        "ausência de individualização",
    ],
}

# Semente de estreia. NÃO é a fonte da busca: o motor lê os
# artigos e monta o próprio vocabulário (dc/vocabulario.py).
# Esta lista só vale enquanto o acervo não foi lido — primeiro
# boot, storage vazio.
CASOS_CONHECIDOS = [
    "Barbacena", "Hospital Colônia de Barbacena",
    "eugenia psiquiátrica", "Liga de Higiene Mental",
    "Renato Kehl", "Francisco de Campos",
    "Força Expedicionária Brasileira", "FEB",
    "pracinhas", "soldados brasileiros",
    "Colônia de Barbacena", "eugenia brasileira",
    "vitimologia", "direito de petição",
]

FONTES_INICIAIS = [
    # nome, tipo, base, credibilidade, intervalo_min, idioma
    ("gdelt-global", "agregador", "https://api.gdeltproject.org",
     "jornalismo", 30, "multi"),
    ("gdelt-br", "agregador", "https://api.gdeltproject.org",
     "jornalismo", 30, "pt"),
    ("gdelt-casos", "agregador", "https://api.gdeltproject.org",
     "jornalismo", 60, "pt"),
    ("dou", "oficial", "https://www.in.gov.br", "oficial", 360, "pt"),
    ("zenodo", "acervo", "https://zenodo.org", "científico", 720, "en"),
    ("zenodo-acervo", "acervo", "https://zenodo.org", "acervo",
     360, "multi"),
    ("crossref", "acervo", "https://api.crossref.org", "científico",
     720, "multi"),
    # acervos: o conhecimento já canonizado (livros, papers)
    ("archive-org", "acervo", "https://archive.org", "acervo",
     1440, "multi"),
    ("google-books", "acervo", "https://www.googleapis.com",
     "acervo", 1440, "pt"),
    ("hathitrust", "acervo", "https://catalog.hathitrust.org",
     "acervo", 1440, "en"),
    ("openalex", "acervo", "https://api.openalex.org",
     "científico", 720, "multi"),
    ("doaj", "acervo", "https://doaj.org", "científico",
     720, "en"),
    ("europe-pmc", "acervo", "https://www.ebi.ac.uk",
     "científico", 720, "en"),
    ("snowball", "acervo", "https://api.openalex.org",
     "científico", 720, "multi"),
    # repositórios e literatura aberta
    ("semantic-scholar", "acervo",
     "https://api.semanticscholar.org", "científico",
     720, "multi"),
    ("openaire", "acervo", "https://api.openaire.eu",
     "acervo", 1440, "multi"),
    ("openlibrary", "acervo", "https://openlibrary.org",
     "acervo", 1440, "multi"),
]


def _ler_arquivo(caminho):
    dados = {}
    try:
        for linha in caminho.read_text(encoding="utf-8").splitlines():
            if "=" in linha and not linha.strip().startswith("#"):
                k, v = linha.split("=", 1)
                dados[k.strip()] = v.strip()
    except OSError:
        pass
    return dados


_LOCAL = _ler_arquivo(ENV_FILE)
_COFRE = _ler_arquivo(COFRE_BOT)


def _get(*chaves):
    for fonte in (_LOCAL, _COFRE, os.environ):
        for c in chaves:
            v = (fonte.get(c) or "").strip()
            if v:
                return v
    return ""


TELEGRAM_TOKEN = _get("TELEGRAM_TOKEN", "TG_TOKEN")
TELEGRAM_DONO = _get("TELEGRAM_DONO", "TG_DONO", "TELEGRAM_CHAT_ID")
# LLM do datacenter: SÓ chave própria (.env ou variável de ambiente).
# Nunca usa LLM_RESERVA_* do cofre — aquela é do bot, paga, e é
# exclusiva do YouTube/Instagram. Sem chave aqui, o agente roda na
# heurística gratuita.
LLM_BASE_URL = _get("DC_LLM_BASE_URL", "LLM_BASE_URL")
LLM_API_KEY = _get("DC_LLM_API_KEY", "LLM_API_KEY", "MODEL_API_KEY",
                   "OPENAI_API_KEY")
LLM_MODEL = _get("DC_LLM_MODEL", "LLM_MODEL")
if not (LLM_BASE_URL and LLM_API_KEY):
    # Workers AI do Cloudflare (grátis): monta o endpoint OpenAI-
    # compatível a partir das credenciais CF que já estão no cofre.
    _cf_conta = _get("CF_ACCOUNT_ID")
    _cf_token = _get("CF_API_TOKEN")
    if _cf_conta and _cf_token:
        LLM_PRINCIPAL_E_CF = True
        LLM_BASE_URL = ("https://api.cloudflare.com/client/v4/"
                        f"accounts/{_cf_conta}/ai/v1")
        LLM_API_KEY = _cf_token
        LLM_MODEL = (LLM_MODEL or _get("LLM_MODEL")
              or "@cf/meta/llama-3.3-70b-instruct-fp8-fast")
    else:
        LLM_BASE_URL = LLM_API_KEY = LLM_MODEL = ""
LLM_PRINCIPAL_E_CF = bool(globals().get("LLM_PRINCIPAL_E_CF"))

# Pool de reservas: JSON no .env, uma linha só. Cada item e um
# provedor OpenAI-compativel; quando um falha (429, 5xx, timeout),
# dc/llm.py cai pro proximo. Ex.:
#   LLM_POOL='[{"url":"https://api.groq.com/openai/v1","key":"gsk_...","model":"llama-3.3-70b-versatile"}]'
import json as _json
LLM_POOL = []
try:
    _pool_bruto = _get("LLM_POOL", "DC_LLM_POOL")
    if _pool_bruto:
        _pool = _json.loads(_pool_bruto)
        if isinstance(_pool, list):
            LLM_POOL = [p for p in _pool if isinstance(p, dict)]
except Exception:
    LLM_POOL = []

LIMIAR = int(_get("LIMIAR_RELEVANCIA") or 55)

# Leitura antes de perguntar: baixa e extrai o texto do candidato
# ANTES de avisar o dono — sem LLM, sem token. Só desce a página
# quem passa do corte de título (LEITURA_MIN_SCORE) e só até
# LEITURA_MAX_CICLO por ciclo, pra não virar raspador de site.
LEITURA_MIN_SCORE = int(_get("LEITURA_MIN_SCORE") or 30)
LEITURA_MAX_CICLO = int(_get("LEITURA_MAX_CICLO") or 12)
LEITURA_MIN_CHARS = int(_get("LEITURA_MIN_CHARS") or 400)

# Modo acúmulo (fase 1): o coletor guarda TUDO em silêncio — link,
# título, resumo, trecho, fonte, data. Sem digest, sem LLM por item.
# O sintetizador (fase 2) lê o acervo em lote e só então fala.
ACUMULO = _get("DC_ACUMULO", "1").strip().lower() not in (
    "0", "false", "nao", "off")

# ciclo principal do worker em segundos (15 min)
CICLO_SEG = int(_get("CICLO_SEG") or 900)

# Sintetizador: a cada SINTESE_INTERVALO_SEG ele pega um lote de
# descobertas 'novo', a LLM tria (serve/descarta) e mapeia cada
# sobrevivente pro parágrafo do artigo que ela sustenta. Quando o
# catálogo aberto junta SINTESE_FECHA_MIN provas (ou passa de
# SINTESE_MAX_HORAS), fecha e pede aprovação no Telegram.
SINTESE_INTERVALO_SEG = int(_get("SINTESE_INTERVALO_SEG") or 4 * 3600)
SINTESE_LOTE = int(_get("SINTESE_LOTE") or 12)
SINTESE_FECHA_MIN = int(_get("SINTESE_FECHA_MIN") or 15)
SINTESE_MAX_HORAS = int(_get("SINTESE_MAX_HORAS") or 72)

# Snowball de citações: quantas sementes validadas por ciclo e
# de quanto em quanto tempo uma semente volta pra fila (citante
# novo aparece com o tempo).
SNOWBALL_SEMENTES = int(_get("SNOWBALL_SEMENTES") or 4)
SNOWBALL_REFRESH_DIAS = int(_get("SNOWBALL_REFRESH_DIAS") or 90)
