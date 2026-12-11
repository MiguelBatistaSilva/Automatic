"""
state/sentry_state.py — Back-end da página Sentry Mode (02/12).

Varre a fila 2N CATI FCB e lista o que dá para corrigir (Edifício "Por definir"
e Item B pelo tombo); o técnico marca e corrige. Regras e correção em
services/sentry.py (as mesmas do Castiel).
"""

import asyncio
import dataclasses
import datetime
import time
import uuid

import reflex as rx

from services import sentry
from state.flow_runner import FlowRunnerState, LogLine


@dataclasses.dataclass
class LinhaSentry:
    chamado: str
    secao: str         # 11/12: o nome da seção do chamado
    edificio: str      # "atual → novo" ou "" (não mexe)
    item_b: str
    motivo: str
    status: str
    erro: bool
    confirmar: bool = False


def _seta(atual: str, novo: str) -> str:
    return f"{atual or 'vazio'} → {novo}" if novo else ""


def _linha(p) -> LinhaSentry:
    return LinhaSentry(p.chamado, p.secao, _seta(p.edificio_atual, p.edificio_novo),
                       _seta(p.item_b_atual, p.item_b_novo), p.motivo, p.status, p.erro,
                       p.confirmar)


_ACOMPANHAR_S = 3
_ACOMPANHAR_MAX_S = 60 * 60


class SentryState(FlowRunnerState, rx.State):  # mixin + rx.State: logs/rodando próprios
    linhas: list[LinhaSentry] = []
    feitas: list[LinhaSentry] = []   # aba Done: corrigidas, até a próxima varredura
    marcados: list[str] = []
    info: str = ""
    aba: str = "fix"   # segmented control: "fix" | "done"
    auto_ligado: bool = False
    ocupado: bool = False    # trava do Assyst pega (varredura automática ou outra aba)
    auto_info: str = ""
    vai_comecar: bool = False   # ligado e na hora: o vigia pega em até 1 min
    _ronda: str = ""
    _religou: bool = False   # 04/12: o carregar achou o vigia morto e religou

    def _ler(self) -> None:
        v = sentry.vigia()
        self.auto_ligado = bool(v.get("ligado"))
        self.ocupado = bool(v.get("rodando")) and \
            time.time() - v.get("desde", 0) < sentry._TRAVA_VELHA_S
        self.vai_comecar = self.auto_ligado and not self.ocupado and \
            v.get("proxima", 0) <= time.time()
        if not self.rodando:   # 03/12: log da última execução (a automática é no backend)
            self.logs = [LogLine(ts=h, tipo=t, msg=m) for h, t, m in sentry.ler_log()]
        if self.ocupado and v.get("auto"):
            self.auto_info = "Varredura automática rodando agora."
        elif self.auto_ligado:
            hora = datetime.datetime.fromtimestamp(v.get("proxima", 0)).strftime("%d/%m %H:%M")
            self.auto_info = f"Próxima varredura automática: {hora}."
        else:
            self.auto_info = f"Desligada (varre a cada {sentry.INTERVALO_MIN} min quando ligada)."

        d = sentry.ultima()
        self.linhas = [_linha(p) for p in d["propostas"]]
        self.feitas = [_linha(p) for p in d["feitos"]]
        validos = {l.chamado for l in self.linhas}
        self.marcados = [c for c in self.marcados if c in validos]
        if not d.get("quando"):
            self.info = f"Ainda não varreu a fila {sentry.FILA}."
        else:
            erros = f" · {len(d['erros'])} aviso(s)" if d["erros"] else ""
            auto = " (automática)" if d.get("auto") else ""
            self.info = (f"Última varredura {d['quando']}{auto}: {d.get('total', 0)} "
                         f"chamado(s), {len(self.linhas)} com correção{erros}.")
        atraso = time.time() - v.get("proxima", 0)
        if self.ocupado and v.get("auto"):
            self.info = f"Varrendo a fila {sentry.FILA}... ({self.info})"
        elif self.vai_comecar and atraso > 120:   # 04/12: diz por que não começou
            motivo = v.get("motivo") or (
                "vigia parado; religuei agora" if self._religou else
                "vigia sem resposta" if not sentry.vigia_vivo() else "aguardando")
            self.info = f"Sentry Mode atrasado: {motivo}. ({self.info})"
        elif self.vai_comecar:
            self.info = f"A varredura começa em até 1 min. ({self.info})"

    @rx.event
    def carregar(self):
        self._religou = sentry.iniciar_vigia()   # 04/12: vigia morto/travado volta
        self._ler()
        if self.ocupado or self.vai_comecar:
            return SentryState.acompanhar

    @rx.event(background=True)
    async def acompanhar(self):
        """Relê enquanto a trava está pega (ex.: a automática rodando)."""
        ronda = uuid.uuid4().hex
        async with self:
            self._ronda = ronda
        fim = time.time() + _ACOMPANHAR_MAX_S
        while time.time() < fim:
            await asyncio.sleep(_ACOMPANHAR_S)
            async with self:
                if self._ronda != ronda:
                    return
                self._ler()
                if not (self.ocupado or self.vai_comecar):
                    return

    @rx.event
    def alternar_auto(self, ligar: bool):
        if not ligar:
            sentry.desligar()
            self._ler()
            return rx.toast.info("Sentry Mode desligado.")
        matricula, _senha = self._credenciais()
        if not matricula:
            return rx.toast.error("Cadastre suas credenciais primeiro.")
        sentry.ligar(matricula)
        sentry.iniciar_vigia()
        self._ler()
        return [rx.toast.success("Sentry Mode ligado."), SentryState.acompanhar]

    @rx.event
    def set_aba(self, aba: str | list[str]):
        self.aba = aba if isinstance(aba, str) else (aba[0] if aba else "fix")

    @rx.event
    def alternar(self, chamado: str):
        if chamado in self.marcados:
            self.marcados = [c for c in self.marcados if c != chamado]
        else:
            self.marcados = self.marcados + [chamado]

    @rx.event
    def marcar_todos(self):
        # 03/12: Edifício pela descrição (confirmar) é marcado um a um.
        pendentes = [l.chamado for l in self.linhas
                     if not l.status.startswith("✅") and not l.confirmar]
        self.marcados = [] if set(pendentes) <= set(self.marcados) and pendentes else pendentes

    def _credenciais(self):
        from services.dados import credenciais
        matricula, senha = credenciais.carregar()
        return (matricula, senha) if matricula and senha else (None, None)

    @rx.event(background=True)
    async def corrigir(self):
        async with self:
            if self.rodando:
                return
            chamados = list(self.marcados)
            matricula, senha = self._credenciais()
            motivo = sentry.pegar(varredura=False) if chamados and matricula else ""
            if chamados and matricula and not motivo:
                self.logs = []
                self.rodando = True
        if not chamados:
            yield rx.toast.error("Marque ao menos um chamado.")
            return
        if not matricula:
            yield rx.toast.error("Cadastre suas credenciais primeiro.")
            return
        if motivo:
            yield rx.toast.info(motivo)
            return

        def worker(log_tela, emit):
            from services.agente.sessao import Sessao

            def log(msg, tipo="info"):   # na tela agora e guardado (Refresh mostra)
                log_tela(msg, tipo)
                sentry.registrar(msg, tipo)
            sentry.limpar_log()
            s = Sessao(matricula, senha, log)
            try:
                log(f"Corrigindo {len(chamados)} chamado(s)...", "status")
                saida = sentry.corrigir(s, chamados)
                ok = sum(1 for v in saida.values() if v[0])
                log(f"Fim: {ok} de {len(saida)}.", "success" if ok == len(saida) else "error")
            finally:
                s.fechar()
                sentry.soltar()

        try:
            async for _ in self._rodar_sync(worker):
                yield
        finally:
            sentry.soltar()   # também se a sessão nem chegou a abrir
        async with self:
            self.rodando = False
            self.marcados = []
            self._ler()
        yield rx.toast.success("Correção concluída.")
