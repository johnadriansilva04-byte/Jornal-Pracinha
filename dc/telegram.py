"""Telegram do Datacenter: digest falado + botão Arquivar + comandos.

Mesmo padrão do Pracinha: stdlib only (urllib), timeout sempre.
O callback 'arc:<id>' manda o worker baixar a fonte sob comando.
"""
import json
import re
import urllib.parse
import urllib.request

from . import config

API = "https://api.telegram.org"


def _post(metodo, dados):
    if not (config.TELEGRAM_TOKEN and config.TELEGRAM_DONO):
        return {}
    url = f"{API}/bot{config.TELEGRAM_TOKEN}/{metodo}"
    corpo = json.dumps(dados).encode()
    req = urllib.request.Request(
        url, data=corpo,
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as exc:
        try:
            detalhe = exc.read().decode()[:200]
        except Exception:
            detalhe = ""
        print(f"[telegram] {metodo} HTTP {exc.code}: {detalhe}",
              flush=True)
        return {}
    except Exception as exc:
        print(f"[telegram] {metodo} falhou: {exc}", flush=True)
        return {}


def _get(metodo, params=None):
    if not config.TELEGRAM_TOKEN:
        return {}
    qs = urllib.parse.urlencode(params or {})
    url = f"{API}/bot{config.TELEGRAM_TOKEN}/{metodo}?{qs}"
    try:
        with urllib.request.urlopen(url, timeout=15) as r:
            return json.loads(r.read().decode())
    except Exception as exc:
        print(f"[telegram] {metodo} falhou: {exc}", flush=True)
        return {}


def configurado():
    return bool(config.TELEGRAM_TOKEN and config.TELEGRAM_DONO)


def digest(descobertas):
    """Digest falado: como o Pracinha conta pro doutor o que achou.
    Só conta como entregue o que o Telegram aceitou de verdade."""
    if not descobertas or not configurado():
        return 0
    achados = descobertas[:4]
    partes = ["🔭 <b>Doutor, o datacenter achou umas coisas "
              "que podem te interessar:</b>\n"]
    botoes = []
    for d in achados:
        fala = d.get("relevancia") or ""
        # trecho do TEXTO lido, não do título: o doutor decide
        # sabendo o que tem dentro
        corpo = (d.get("texto") or d.get("trecho") or "")
        trecho = " ".join(corpo.split())[:240]
        partes.append(
            "\n📄 <b>" + _esc(d.get("titulo") or "(sem título)")
            + "</b>\n🗣️ " + _esc(fala) + "\n🔗 <a href=\""
            + _esc_url(d["url"]) + "\">abrir a fonte</a> · "
            + _esc(d.get("fonte_nome") or "") + " ("
            + _esc(d.get("credibilidade") or "?") + ")\n"
            + ("💬 <i>" + _esc(trecho) + "…</i>\n" if trecho else ""))
        did = str(d["id"])
        botoes.append([
            {"text": "📥 Arquivar #" + did,
             "callback_data": "arc:" + did},
            {"text": "📝 Rascunho",
             "callback_data": "rsc:" + did},
            {"text": "🗑 Descartar",
             "callback_data": "des:" + did}])
    botoes.append([{"text": "🔎 Buscar no acervo",
                    "callback_data": "busca"}])
    texto = "".join(partes)[:4000]
    resp = _post("sendMessage", {
        "chat_id": config.TELEGRAM_DONO,
        "text": texto,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
        "reply_markup": {"inline_keyboard": botoes}})
    if not resp.get("ok"):
        resp = _post("sendMessage", {
            "chat_id": config.TELEGRAM_DONO,
            "text": re.sub(r"<[^>]+>", "", texto)[:4000],
            "disable_web_page_preview": True})
    return len(achados) if resp.get("ok") else 0


def comandos_pendentes(offset=0):
    """getUpdates: callbacks (arc:id) e mensagens de texto (/buscar)."""
    resp = _get("getUpdates", {"offset": offset, "timeout": 0})
    acoes = []
    for u in (resp.get("result") or []):
        cq = u.get("callback_query") or {}
        dados = cq.get("data") or ""
        if dados:
            acoes.append({"tipo": "callback", "acao": dados,
                          "query_id": cq.get("id") or "",
                          "chat": str(((cq.get("message") or {})
                                       .get("chat") or {}).get("id") or "")})
        msg = u.get("message") or {}
        texto = (msg.get("text") or "").strip()
        chat = str((msg.get("chat") or {}).get("id") or "")
        if texto and chat == str(config.TELEGRAM_DONO):
            acoes.append({"tipo": "texto", "acao": texto, "chat": chat})
        offset = u.get("update_id", offset) + 1
    return acoes, offset


def responder_callback(query_id, texto=""):
    _post("answerCallbackQuery",
          {"callback_query_id": query_id, "text": texto[:200]})


def avisar_botoes(texto, botoes):
    """Mensagem com teclado inline: botoes = [[{text, callback_data}]]."""
    _post("sendMessage", {
        "chat_id": config.TELEGRAM_DONO,
        "text": texto[:4000],
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
        "reply_markup": {"inline_keyboard": botoes}})


def avisar(texto):
    _post("sendMessage", {"chat_id": config.TELEGRAM_DONO,
                          "text": texto[:4000],
                          "parse_mode": "HTML",
                          "disable_web_page_preview": True})


def _esc(t):
    return (str(t or "").replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;"))


def _esc_url(u):
    return _esc(u).replace('"', "&quot;")
