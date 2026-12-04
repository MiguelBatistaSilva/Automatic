"""
bot/commands/cmd_sentry.py — Sentry Mode no Telegram (04/12).

A varredura continua sendo a do app (services/sentry.py, a cada 30 min). O bot
só olha o resultado guardado: quando aparece chamado NOVO na lista "To fix",
manda a lista para quem ligou o Sentry Mode (o chat cuja /credencial é a
matrícula de quem ligou), com um botão por chamado (☐/☑), "Select all" e
"Fix selected" — igual à página. Sem comando (decisão dele, 04/12).

A correção é a mesma da página (sentry.corrigir) e usa a mesma trava: nunca
abre sessão junto com a varredura, o Fix da página ou o Sentinela. Roda com a
credencial do chat; no --teste do bot, só simula.
"""

import asyncio
import json
import logging
import threading

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import Application, ContextTypes

from bot.comum import liberado
from bot.services import credencial_servico
from services import sentry
from services.dados import db

log = logging.getLogger("bot.sentry")

_CHAVE = "sentry_telegram"     # {"avisados": [chamados já mandados]}
_CHECAGEM_S = 60
_MAX_BOTOES = 40

# Marcados por mensagem: (chat_id, message_id) -> {"lista": [...], "marcados": set()}
_MENSAGENS: dict[tuple[int, int], dict] = {}
_CORRIGINDO: set[int] = set()   # chats com Fix em andamento
TAREFA = None   # o laço vigiar (referência: a task não some no GC)


# --------------------------------------------------------------------------- #
# Texto e botões
# --------------------------------------------------------------------------- #

def _pendentes() -> list[sentry.Proposta]:
    return [p for p in sentry.ultima()["propostas"] if not p.status.startswith("✅")]


def _linha(p: sentry.Proposta) -> str:
    partes = []
    if p.edificio_novo:
        partes.append(f"Edifício: {p.edificio_atual or 'vazio'} → {p.edificio_novo}")
    if p.item_b_novo:
        partes.append(f"Item B: {p.item_b_atual or 'vazio'} → {p.item_b_novo}")
    marca = "🟠" if p.confirmar else "🔹"
    extra = " (confira)" if p.confirmar else ""
    erro = f"\n    {p.status}" if p.status else ""
    return f"{marca} {p.chamado}{extra}\n    " + "\n    ".join(partes) + erro


def _texto(lista: list[sentry.Proposta], novos: int = 0) -> str:
    quando = sentry.ultima().get("quando", "")
    novo = f" ({novos} novo(s))" if novos else ""
    cab = f"🛡️ Sentry Mode · {quando}\n{len(lista)} chamado(s) para corrigir{novo}:\n\n"
    corpo = "\n".join(_linha(p) for p in lista[:_MAX_BOTOES])
    resto = f"\n\n+{len(lista) - _MAX_BOTOES} na página do Jarvis." \
        if len(lista) > _MAX_BOTOES else ""
    rodape = "\n\n🟠 = Edifício pela descrição: confira antes (o Select all pula)."
    return (cab + corpo + resto + rodape)[:4000]


def _teclado(lista: list[str], marcados: set[str]) -> InlineKeyboardMarkup:
    laranja = {p.chamado for p in _pendentes() if p.confirmar}
    botoes = [InlineKeyboardButton(
        f"{'☑' if c in marcados else '☐'} {'🟠 ' if c in laranja else ''}{c}",
        callback_data=f"sn:t:{c}") for c in lista[:_MAX_BOTOES]]
    linhas = [botoes[i:i + 2] for i in range(0, len(botoes), 2)]
    linhas.append([InlineKeyboardButton("Select all", callback_data="sn:a"),
                   InlineKeyboardButton(f"Fix selected ({len(marcados)})",
                                        callback_data="sn:f")])
    return InlineKeyboardMarkup(linhas)


# --------------------------------------------------------------------------- #
# Aviso automático
# --------------------------------------------------------------------------- #

def _ler_avisados() -> set[str]:
    r = db.consultar("SELECT valor FROM app_config WHERE chave = ?", (_CHAVE,))
    try:
        return set(json.loads(r[0]["valor"]).get("avisados", [])) if r else set()
    except Exception:
        return set()


def _gravar_avisados(chamados: set[str]) -> None:
    with db.transacao() as con:
        con.execute("INSERT OR REPLACE INTO app_config VALUES (?, ?)",
                    (_CHAVE, json.dumps({"avisados": sorted(chamados)})))


def _destinos() -> list[int]:
    """Chats cuja /credencial é a matrícula de quem ligou o Sentry Mode."""
    v = sentry.vigia()
    if not v.get("ligado") or not v.get("matricula"):
        return []
    return [int(c) for c, m in credencial_servico._ler_mapa().items()
            if m == v["matricula"]]


async def _avisar(app: Application) -> None:
    v = sentry.vigia()
    if v.get("rodando") and v.get("auto"):
        return   # espera a varredura terminar
    lista = _pendentes()
    atuais = {p.chamado for p in lista}
    avisados = _ler_avisados()
    novos = atuais - avisados
    if novos:
        for chat_id in _destinos():
            msg = await app.bot.send_message(chat_id, _texto(lista, len(novos)),
                                             reply_markup=_teclado([p.chamado for p in lista],
                                                                   set()))
            _MENSAGENS[(chat_id, msg.message_id)] = {
                "lista": [p.chamado for p in lista], "marcados": set()}
    if atuais != avisados:   # quem saiu da lista e voltar, é avisado de novo
        _gravar_avisados(atuais)


async def vigiar(app: Application) -> None:
    """Laço do bot: confere a lista do Sentry a cada minuto."""
    while True:
        try:
            await _avisar(app)
        except Exception:
            log.exception("Sentry: falha ao avisar no Telegram")
        await asyncio.sleep(_CHECAGEM_S)


# --------------------------------------------------------------------------- #
# Botões
# --------------------------------------------------------------------------- #

async def botao(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not liberado(update):
        await q.answer()
        return
    chat_id, msg = q.message.chat_id, q.message
    pendentes = {p.chamado: p for p in _pendentes()}
    estado = _MENSAGENS.get((chat_id, msg.message_id))
    if estado is None:   # bot reiniciado: começa sem marcados
        estado = {"lista": list(pendentes), "marcados": set()}
        _MENSAGENS[(chat_id, msg.message_id)] = estado
    _, acao, *resto = q.data.split(":", 2)
    marcados: set[str] = estado["marcados"]

    if acao == "t":
        c = resto[0]
        if c not in pendentes:
            await q.answer(f"{c} não está mais na lista.")
            return
        marcados.symmetric_difference_update({c})
    elif acao == "a":
        certos = {c for c in estado["lista"] if c in pendentes and not pendentes[c].confirmar}
        if certos and certos <= marcados:
            marcados.clear()
        else:
            marcados.clear()
            marcados.update(certos)
    elif acao == "f":
        alvo = [c for c in estado["lista"] if c in marcados and c in pendentes]
        if not alvo:
            await q.answer("Marque ao menos um chamado.")
            return
        if chat_id in _CORRIGINDO:
            await q.answer("Já estou corrigindo.")
            return
        await q.answer()
        await _corrigir(context, chat_id, msg, alvo)
        return
    await q.answer()
    try:
        await msg.edit_reply_markup(_teclado(estado["lista"], marcados))
    except Exception:
        pass   # "message is not modified"


async def _corrigir(context, chat_id: int, msg, chamados: list[str]) -> None:
    from bot.commands.cmd_assistente import TESTE

    matricula, senha = credencial_servico.carregar_de(chat_id)
    if not (matricula and senha):
        await context.bot.send_message(chat_id, "❌ Cadastre sua credencial do Assyst (/credencial).")
        return
    motivo = sentry.pegar(varredura=False)
    if motivo:
        await context.bot.send_message(chat_id, f"⏳ {motivo}")
        return
    _CORRIGINDO.add(chat_id)
    _MENSAGENS.pop((chat_id, msg.message_id), None)
    try:
        await msg.edit_reply_markup(None)   # a lista vira histórico
    except Exception:
        pass
    simulacao = " (simulação)" if TESTE else ""
    status = await context.bot.send_message(
        chat_id, f"⏳ Corrigindo {len(chamados)} chamado(s){simulacao}...")
    loop = asyncio.get_running_loop()
    pronto: asyncio.Future = loop.create_future()

    def rodar():
        # Thread própria: o Playwright sync se prende à thread que o abriu.
        from services.agente.sessao import Sessao
        saida, erro = {}, ""
        try:
            sentry.limpar_log()   # a página mostra este Fix no Registro de Execução
            sentry.registrar(f"Corrigindo {len(chamados)} chamado(s) pelo Telegram...", "status")
            s = Sessao(matricula, senha, sentry.registrar, modo_teste=TESTE, chat_id=chat_id)
            try:
                saida = sentry.corrigir(s, chamados)
                ok = sum(1 for v in saida.values() if v[0])
                sentry.registrar(f"Fim: {ok} de {len(saida)}.",
                                 "success" if ok == len(saida) else "error")
            finally:
                s.fechar()
        except Exception as e:
            erro = str(e)
            sentry.registrar(f"Falhou: {e}", "error")
        finally:
            sentry.soltar()
            loop.call_soon_threadsafe(pronto.set_result, (saida, erro))

    threading.Thread(target=rodar, daemon=True, name="sentry-telegram").start()
    try:
        saida, erro = await pronto
    finally:
        _CORRIGINDO.discard(chat_id)
        try:
            await status.delete()
        except Exception:
            pass
    from services.agente.ferramentas.verificacoes import marca_correcao
    linhas = [f"{marca_correcao(ok, texto)} {c}: {texto}" for c, (ok, texto) in saida.items()]
    if erro:
        linhas.append(f"❌ {erro}")
    await context.bot.send_message(
        chat_id, (f"🛡️ Resultado do Fix{simulacao}:\n\n" + "\n".join(linhas))[:4000]
        if linhas else "Nada foi corrigido.")
