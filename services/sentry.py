"""
services/sentry.py — Página Sentry Mode (02/12): confere os campos da fila.

Primeira parte do "vigia chefe" (decisões dele, 02/12):
  - só a fila 2N CATI FCB;
  - varredura PRÓPRIA (o Sentinela do Iniciar Atendimento continua separado);
  - NADA é corrigido sozinho: a varredura monta a lista do que corrigiria e o
    técnico marca e manda corrigir (02/12: sem botão de simular).

O que entra na lista é só o que tem resposta CERTA — as mesmas regras do
Castiel (verificacoes._antes_corrigir):
  - Edifício "Por definir" com sugestão da triagem que não pede confirmação
    (07/12: a que pede confirmação e seção da Comarca de Fortaleza entram como
    "confira", fora do Select all);
  - Item B vazio ou IC NÃO LOCALIZADO com UM tombo na descrição (-> *tombo).
A correção é o mesmo laço do Castiel (verificacoes._executar_correcoes): relê a
tela antes de gravar, não mexe no que já está certo, recupera queda de sessão
e anota no lote ("Meus fluxos"). Nenhum arquivo de fluxo foi mexido.

A última varredura fica em app_config['sentry_revisao'] (JSON) para a página
mostrar ao reabrir. Nome do usuário afetado e descrição NÃO são guardados.

Corrigidos (03/12; substituiu o "Ignore"): o que o Fix corrigiu sai da lista
e vai para "feitos" (aba Done), para o técnico conferir; a próxima varredura
começa sem eles.

Varredura automática (02/12; 03/12 de hora em hora, lendo a fila inteira, e
sem o "Scan now"): ligada na página (só monta a lista; corrigir continua sendo o Fix selected). Roda no backend do
app (lifespan em automatic_app.py), com o login de quem ligou. Varredura, Fix e
a automática usam a mesma trava (app_config['sentry_vigia'].rodando): nunca
abrem duas sessões do Assyst juntas — e esperam o Sentinela do Iniciar
Atendimento terminar, porque a mesma matrícula em dois lugares derruba a sessão.
"""

import dataclasses
import datetime
import json
import logging
import threading
import time

from services.dados import db

FILA = "2N CATI FCB"
_CHAVE = "sentry_revisao"
_CHAVE_VIGIA = "sentry_vigia"
# 03/12: tombo que o Fix não achou no Assyst (ou com vários itens), por chamado:
# o Item B fica IC NÃO LOCALIZADO e as varreduras não propõem esse tombo de novo.
# Sai daqui quando o chamado sai da fila.
_CHAVE_SEM_TOMBO = "sentry_sem_tombo"
_CHAVE_LOG = "sentry_log"    # 03/12: log da última execução (auto ou Fix), para a página
_MAX_LOG = 400
INTERVALO_MIN = 30
_CHECAGEM_S = 60
_TRAVA_VELHA_S = 3600        # trava mais velha que isso = execução que morreu
_MAX_FALHAS_SEGUIDAS = 3

log = logging.getLogger("sentry")


@dataclasses.dataclass
class Proposta:
    chamado: str
    secao: str = ""              # 11/12: para o técnico conferir na tela
    edificio_atual: str = ""
    edificio_novo: str = ""      # "" = não mexe
    item_b_atual: str = ""
    item_b_novo: str = ""        # "" = não mexe
    motivo: str = ""
    status: str = ""             # "" = ainda não corrigido; senão o resultado
    erro: bool = False
    confirmar: bool = False      # 03/12: Edifício pela descrição — o Select all pula

    def correcao(self) -> dict:
        c = {}
        if self.edificio_novo:
            c["edificio"] = self.edificio_novo
        if self.item_b_novo:
            c["item_b"] = self.item_b_novo
        return c


# --------------------------------------------------------------------------- #
# Estado guardado
# --------------------------------------------------------------------------- #

def _ler_json(chave: str) -> dict:
    r = db.consultar("SELECT valor FROM app_config WHERE chave = ?", (chave,))
    try:
        d = json.loads(r[0]["valor"]) if r else {}
    except (ValueError, KeyError, TypeError):
        d = {}
    return d if isinstance(d, dict) else {}


def _gravar_json(con, chave: str, d: dict) -> None:
    con.execute("INSERT OR REPLACE INTO app_config VALUES (?, ?)",
                (chave, json.dumps(d, ensure_ascii=False)))


def ultima() -> dict:
    """{quando, total, propostas: [Proposta], erros: [str]} da última varredura."""
    d = _ler_json(_CHAVE)
    d["propostas"] = [Proposta(**p) for p in d.get("propostas") or []]
    d["feitos"] = [Proposta(**p) for p in d.get("feitos") or []]   # aba Done
    d.setdefault("erros", [])
    return d


def _guardar(d: dict) -> None:
    d = {**d, "propostas": [dataclasses.asdict(p) for p in d["propostas"]],
         "feitos": [dataclasses.asdict(p) for p in d.get("feitos") or []]}
    with db.transacao() as con:
        _gravar_json(con, _CHAVE, d)


def vigia() -> dict:
    """{ligado, matricula, proxima (epoch), rodando, desde, auto}."""
    return _ler_json(_CHAVE_VIGIA)


def _sentinela_rodando() -> bool:
    try:
        from services.agente import sentinela
        return bool(sentinela.estado().get("rodando"))
    except Exception:
        return False


def ligar(matricula: str) -> None:
    """Liga a automática; a 1ª varredura sai em até 1 min."""
    with db.transacao() as con:
        v = _ler_json(_CHAVE_VIGIA)
        v.update({"ligado": True, "matricula": matricula, "proxima": time.time()})
        _gravar_json(con, _CHAVE_VIGIA, v)


def desligar() -> None:
    with db.transacao() as con:
        v = _ler_json(_CHAVE_VIGIA)
        v["ligado"] = False
        _gravar_json(con, _CHAVE_VIGIA, v)


def pegar(auto: bool = False, varredura: bool = True) -> str:
    """Pega a trava. "" = pegou; senão o motivo de não ter pegado.
    auto=True só pega se estiver ligada e na hora. Toda varredura (manual ou
    automática) empurra a próxima automática para INTERVALO_MIN depois."""
    with db.transacao() as con:
        v = _ler_json(_CHAVE_VIGIA)
        agora = time.time()
        if v.get("rodando") and agora - v.get("desde", 0) < _TRAVA_VELHA_S:
            return "Já está rodando."
        # 03/12: horário marcado no esquema antigo (3 h) não segura o novo.
        if v.get("proxima", 0) > agora + INTERVALO_MIN * 60:
            v["proxima"] = agora
        if auto and (not v.get("ligado") or agora < v.get("proxima", 0)):
            return "fora da hora"
        if _sentinela_rodando():
            return "O Sentry Mode do Iniciar Atendimento está varrendo; tente em alguns minutos."
        v.update({"rodando": True, "desde": agora, "auto": auto})
        if varredura and v.get("ligado"):
            v["proxima"] = agora + INTERVALO_MIN * 60
        _gravar_json(con, _CHAVE_VIGIA, v)
        return ""


def soltar() -> None:
    with db.transacao() as con:
        v = _ler_json(_CHAVE_VIGIA)
        v["rodando"] = False
        _gravar_json(con, _CHAVE_VIGIA, v)


def limpar_log() -> None:
    with db.transacao() as con:
        _gravar_json(con, _CHAVE_LOG, {"linhas": []})


def registrar(msg: str, tipo: str = "info") -> None:
    """Uma linha no log da página (a varredura automática roda no backend, sem
    tela: a página lê daqui). Nunca levanta."""
    try:
        with db.transacao() as con:
            d = _ler_json(_CHAVE_LOG)
            linhas = (d.get("linhas") or [])[-(_MAX_LOG - 1):]
            linhas.append([time.strftime("%H:%M:%S"), tipo, str(msg)])
            _gravar_json(con, _CHAVE_LOG, {"linhas": linhas})
    except Exception:
        log.exception("Sentry: falha ao gravar o log")


def ler_log() -> list[list[str]]:
    """[[hora, tipo, msg]] da última execução."""
    return _ler_json(_CHAVE_LOG).get("linhas") or []


def _rodar_auto(v: dict) -> None:
    from services.agente.sessao import Sessao
    from services.dados import credenciais

    try:
        limpar_log()
        registrar("Varredura automática iniciada.", "status")
        matricula, senha = credenciais.carregar()
        if matricula != v.get("matricula") or not senha:
            d = ultima()
            d["erros"] = d.get("erros", []) + [
                "varredura automática não rodou: a credencial do app não é a de quem ligou"]
            _guardar(d)
            registrar("Não rodei: a credencial do app não é a de quem ligou o Auto scan.",
                      "error")
            return
        s = Sessao(matricula, senha, registrar)
        try:
            varrer(s, registrar, auto=True)
        except Exception as e:
            registrar(f"Falhou: {e}", "error")
            raise
        finally:
            s.fechar()
    finally:
        soltar()


_thread: threading.Thread | None = None
_lock = threading.Lock()
_batida = 0.0   # 04/12: última volta do laço (a página vê se o vigia está vivo)


def _anotar(motivo: str) -> None:
    """04/12: por que a automática não começou nesta checagem ("" = começou ou
    não era a hora). A página mostra quando a varredura atrasa. Nunca levanta."""
    try:
        with db.transacao() as con:
            v = _ler_json(_CHAVE_VIGIA)
            if v.get("motivo", "") != motivo:
                v["motivo"] = motivo
                _gravar_json(con, _CHAVE_VIGIA, v)
    except Exception:
        log.exception("Sentry: falha ao anotar o motivo")


def vigia_vivo() -> bool:
    """O laço deu a volta há pouco (no meio de uma varredura, até a trava velha)."""
    if _thread is None or not _thread.is_alive():
        return False
    limite = _TRAVA_VELHA_S if vigia().get("rodando") else 3 * _CHECAGEM_S
    return time.time() - _batida < limite


def iniciar_vigia() -> bool:
    """Liga o laço da automática neste processo (thread própria: o Playwright
    sync se prende à thread que o abriu). 04/12: se o laço morreu ou travou,
    liga outro — a página chama ao abrir, no Refresh e ao ligar o botão.
    True = (re)ligou agora."""
    global _thread, _batida
    with _lock:
        if _thread is not None and vigia_vivo():
            return False
        primeira = _thread is None

        def laco():
            global _batida
            if primeira:   # execução que caiu no meio (app fechado) não trava para sempre
                try:
                    soltar()
                except Exception:
                    log.exception("Sentry: falha ao limpar a trava")
            eu = threading.current_thread()
            while _thread is eu:   # religado: o laço velho (se destravar) sai
                _batida = time.time()
                try:
                    motivo = pegar(auto=True)
                    _anotar("" if motivo in ("", "fora da hora") else motivo)
                    if motivo == "":
                        _rodar_auto(vigia())
                except Exception as e:
                    log.exception("Falha na varredura automática do Sentry")
                    _anotar(f"erro no vigia: {e}")
                time.sleep(_CHECAGEM_S)

        _batida = time.time()
        _thread = threading.Thread(target=laco, daemon=True, name="sentry")
        _thread.start()
        return not primeira


# --------------------------------------------------------------------------- #
# Varredura (só leitura)
# --------------------------------------------------------------------------- #

def sem_tombo() -> dict[str, str]:
    """{chamado: '*tombo'} que o Assyst não achou."""
    return _ler_json(_CHAVE_SEM_TOMBO)


def _guardar_sem_tombo(d: dict[str, str]) -> None:
    with db.transacao() as con:
        _gravar_json(con, _CHAVE_SEM_TOMBO, d)


def propor(f, tombo_nao_achado: str = "") -> "Proposta | None":
    """O que corrigir numa Ficha, com as regras do Castiel. None = nada certo."""
    from services.agente.ferramentas.verificacoes import item_b_a_corrigir
    from services.agente.triagem import triar_ficha

    from services.agente.triagem import FCB, edificio_da_descricao, secao_de_fortaleza

    t = triar_ficha(f)
    e, b = t.edificio, t.item_b
    p = Proposta(chamado=f.numero, secao=f.secao, edificio_atual=f.edificio,
                 item_b_atual=f.item_b)
    motivos = []
    if e.por_definir:
        # 03/12: o Edifício é onde o atendimento acontece — a descrição manda.
        # Bate com a seção = certo; só a descrição (ou contra a seção) = o
        # técnico confirma (fica fora do Select all).
        certo = e.sugerido if e.sugerido and "confirme" not in e.motivo else ""
        pela_desc, trecho = edificio_da_descricao(f.local_descrito, f.pedido_com_linhas)
        if pela_desc and pela_desc == certo:
            p.edificio_novo = certo
            motivos.append(f"Edifício: {e.motivo}; descrição cita \"{trecho}\"")
        elif pela_desc:
            p.edificio_novo, p.confirmar = pela_desc, True
            contra = f"; seção aponta {e.sugerido}" if e.sugerido else "; seção sem histórico"
            motivos.append(f"Edifício: descrição cita \"{trecho}\"{contra} — confira")
        elif certo:
            p.edificio_novo = certo
            motivos.append(f"Edifício: {e.motivo}")
        elif e.sugerido:   # 07/12: sugestão incerta ("confirme") aparece para conferir
            p.edificio_novo, p.confirmar = e.sugerido, True
            motivos.append(f"Edifício: {e.motivo.replace('; confirme', '').replace(', confirme', '')}"
                           " — confira")
        elif secao_de_fortaleza(f.secao):   # 03/12 varas; 07/12 qualquer seção
            p.edificio_novo, p.confirmar = FCB, True
            motivos.append("Edifício: seção da Comarca de Fortaleza; "
                           "descrição não diz o local — confira")
    if item_b_a_corrigir(b) and b.sugerido != tombo_nao_achado:
        p.item_b_novo = b.sugerido
        # 03/12: aqui não cai para IC NÃO LOCALIZADO (ver flow_corrigir_chamado_pw)
        motivos.append(f"Item B: {b.motivo.split(' (se não achar')[0]}")
    p.motivo = " · ".join(motivos)
    return p if p.correcao() else None


def varrer(s, log=lambda m, t="info": None, auto: bool = False) -> dict:
    """Lê a fila e as fichas; guarda e devolve a lista. Não grava nada no
    Assyst. Queda de sessão: reloga uma vez e relê (Sessao.ler).
    O resultado de um Fix (⚠️/❌) fica na linha enquanto a proposta for a mesma."""
    from services.agente.ficha import ler_ficha
    from services.agente.sessao import CAIU_DE_NOVO
    from services.fluxos.flow_minhafila_pw import ler_fila

    quieto = lambda m, t="info": None   # o log dos fluxos é detalhado demais aqui
    agora = datetime.datetime.now().strftime("%d/%m %H:%M")
    res = {"quando": agora, "total": 0, "propostas": [], "erros": [], "auto": auto}
    antes = {p.chamado: p for p in ultima()["propostas"]}
    page = s.pagina()
    log(f"Lendo a fila {FILA}...", "status")
    fila = s.ler(lambda: ler_fila(page, quieto, FILA))
    if fila is None:
        res["erros"].append("não consegui abrir a fila")
        log("Não consegui abrir a fila.", "error")
        _guardar(res)
        return res
    refs = [c["referencia"] for c in fila if c.get("referencia")]
    res["total"] = len(refs)
    log(f"{res['total']} chamado(s) na fila.", "info")
    nao_achados = sem_tombo()
    if any(c not in refs for c in nao_achados):   # saiu da fila, sai daqui
        nao_achados = {c: v for c, v in nao_achados.items() if c in refs}
        _guardar_sem_tombo(nao_achados)

    seguidas = 0
    for n, ref in enumerate(refs, 1):
        if s.parou:
            res["erros"].append(f"{CAIU_DE_NOVO} {len(refs) - n + 1} chamado(s) não lido(s).")
            log(CAIU_DE_NOVO, "error")
            break
        log(f"[{n}/{len(refs)}] {ref}", "status")
        f = s.ler(lambda: ler_ficha(lambda: page, ref, quieto, recente=False))
        if f is None:
            seguidas += 1
            res["erros"].append(f"{ref}: não abriu")
            log(f"{ref}: não abriu.", "error")
            if seguidas >= _MAX_FALHAS_SEGUIDAS:
                res["erros"].append(f"Parei: {seguidas} chamados seguidos não abriram; "
                                    f"{len(refs) - n} não lido(s).")
                log("Parei: 3 chamados seguidos não abriram.", "error")
                break
            continue
        seguidas = 0
        p = propor(f, nao_achados.get(ref, ""))
        if p:
            velho = antes.get(ref)
            if velho and velho.correcao() == p.correcao() and velho.status                     and not velho.status.startswith("✅"):
                p.status, p.erro = velho.status, velho.erro
            res["propostas"].append(p)
            log(f"{ref}: {p.motivo}", "info")
    log(f"Fim: {len(res['propostas'])} chamado(s) com correção.", "success")
    _guardar(res)
    return res


# --------------------------------------------------------------------------- #
# Correção (o laço do Castiel)
# --------------------------------------------------------------------------- #

def corrigir(s, chamados: list[str]) -> dict[str, tuple[bool, str]]:
    """Corrige os chamados marcados, com o que a última varredura propôs.
    Simulação = s.modo_teste. Guarda o resultado de cada um na lista."""
    from services.agente.ferramentas.verificacoes import _executar_correcoes, marca_correcao

    d = ultima()
    por_numero = {p.chamado: p for p in d["propostas"]}
    alvos = {c: por_numero[c].correcao() for c in chamados if c in por_numero}
    saida = _executar_correcoes({"correcoes": alvos}, s)
    for numero, (ok, texto) in saida.items():
        p = por_numero[numero]
        marca = marca_correcao(ok, texto)
        sufixo = " (simulação)" if s.modo_teste else ""
        p.status = f"{marca} {texto}{sufixo}"
        p.erro = marca != "✅"
    if not s.modo_teste:   # 03/12: corrigido vai para a aba Done até a próxima varredura
        # Tombo não achado (⚠️) também: não há o que fazer, fica IC NÃO LOCALIZADO.
        nao_achados = sem_tombo()
        for numero, (ok, texto) in saida.items():
            p = por_numero[numero]
            if ok and p.item_b_novo and ("não localizado no Assyst" in texto
                                         or "itens no Assyst" in texto):
                nao_achados[numero] = p.item_b_novo
        _guardar_sem_tombo(nao_achados)
        feitos = [p for p in d["propostas"] if saida.get(p.chamado, (False,))[0]]
        d["feitos"] = d.get("feitos", []) + feitos
        d["propostas"] = [p for p in d["propostas"] if p not in feitos]
    _guardar(d)
    return saida
