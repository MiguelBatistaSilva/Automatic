"""
state/atendimento_state.py — Back-end da página Iniciar Atendimento.

O técnico agenda chamados (em Atendimento Programado) para iniciar numa data/hora.
A agenda é a mesma do Assistente: a tabela `tarefas` do banco, por
`services/agente/agendados.py`. Quem inicia é o vigia de lá, que roda no backend,
então não há mais o botão de ativar nem o laço nesta tela (05/11): antes a agenda
vivia só na memória da tela e se perdia ao reiniciar.

18/11: o agendamento manual saiu da tela (o Modo Sentinela agenda pela fila; o
Assistente continua agendando). No lugar, "Varrer agora". A tabela mostra o
usuário afetado.

A tabela lê o banco ao abrir a tela, a cada ação e no botão Atualizar. 02/12:
enquanto a varredura está para começar ou rodando, a tela relê sozinha (o
"Varrer agora" fica travado e o andamento vai no tooltip dele).
"""

import asyncio
import dataclasses
import time
import uuid

import reflex as rx

from services.agente import agendados


@dataclasses.dataclass
class AgendaItem:
    id: str
    chamado: str
    afetado: str
    quando_label: str
    status: str
    detalhe: str


_ACOMPANHAR_S = 3            # releitura enquanto varre
_ACOMPANHAR_MAX_S = 60 * 60  # teto de segurança


class AtendimentoState(rx.State):
    agenda: list[AgendaItem] = []
    # 04/12: contagem ao lado de "Agenda"
    n_agendados: int = 0    # ainda vão iniciar (pendentes/aguardando/executando)
    # Modo Sentinela (13/11): services/agente/sentinela.py
    sentinela_ligado: bool = False
    sentinela_rodando: bool = False
    sentinela_info: str = ""
    _ronda: str = ""

    def _ler_agenda(self) -> None:
        from services.dados import credenciais
        pendentes, encerrados = agendados.listar(credenciais._ler_matricula())
        self.agenda = [AgendaItem(t["id"], t["chamado"], t["afetado"], t["quando"], t["status"], t["detalhe"])
                       for t in pendentes + encerrados]
        self.n_agendados = len(pendentes)

    def _ler_sentinela(self) -> None:
        from datetime import datetime as _dt
        from services.agente import sentinela
        e = sentinela.estado()
        self.sentinela_ligado = bool(e.get("ligado"))
        # 02/12: "Varrer agora" já pedido conta como varrendo — o vigia leva
        # até 1 min para pegar, e o botão ficava clicável nesse meio tempo.
        vai_comecar = not e.get("rodando") and e.get("proxima", 0) <= time.time()
        self.sentinela_rodando = self.sentinela_ligado and (bool(e.get("rodando")) or vai_comecar)
        r = e.get("resumo") or {}
        if not self.sentinela_ligado:
            self.sentinela_info = "Varre a fila 2N CATI FCB a cada 5 h e agenda os Programados."
        elif e.get("rodando"):
            andamento = f": {e['progresso']}" if e.get("progresso") else ""
            self.sentinela_info = f"Varrendo a fila {sentinela.FILA}{andamento}."
        elif vai_comecar:
            self.sentinela_info = "A varredura começa em até 1 min."
        else:
            proxima = _dt.fromtimestamp(e.get("proxima", 0)).strftime("%d/%m %H:%M")
            # 07/12: quantos da fila foram lidos — leitura cortada aparece aqui
            ultima = (f"Última varredura {r['quando']}: {r.get('total', 0)} chamados lidos "
                      f"da fila, {r.get('programados', 0)} Programados"
                      + (f", {len(r['erros'])} aviso(s)" if r.get("erros") else "")
                      if r else "Ainda não varreu")
            self.sentinela_info = f"{ultima}; próxima {proxima}."

    @rx.event
    def carregar(self):
        self._ler_agenda()
        self._ler_sentinela()
        if self.sentinela_rodando:
            return AtendimentoState.acompanhar

    @rx.event(background=True)
    async def acompanhar(self):
        """Relê enquanto a varredura está para começar ou rodando; para sozinho
        quando ela termina (e relê a agenda, que ela pode ter mudado)."""
        ronda = uuid.uuid4().hex
        async with self:
            self._ronda = ronda
        fim = time.time() + _ACOMPANHAR_MAX_S
        while time.time() < fim:
            await asyncio.sleep(_ACOMPANHAR_S)
            async with self:
                if self._ronda != ronda:
                    return
                self._ler_sentinela()
                if not self.sentinela_rodando:
                    self._ler_agenda()
                    return

    @rx.event
    def alternar_sentinela(self):
        from services.agente import sentinela
        from services.dados import credenciais
        if self.sentinela_ligado:
            sentinela.desligar()
            self._ler_sentinela()
            return rx.toast.info("Sentry Mode desligado.")
        matricula, senha = credenciais.carregar()
        if not matricula or not senha:
            return rx.toast.error("Cadastre suas credenciais primeiro.")
        sentinela.ligar(matricula)
        self._ler_sentinela()
        return [rx.toast.success("Sentry Mode ligado."), AtendimentoState.acompanhar]

    @rx.event
    def varrer_agora(self):
        from services.agente import sentinela
        if not sentinela.varrer_agora():
            self._ler_sentinela()
            if self.sentinela_rodando:
                return rx.toast.info("Já está varrendo.")
            return rx.toast.error("Ligue o Sentry Mode primeiro.")
        self._ler_sentinela()
        return [rx.toast.success("Varredura iniciada."), AtendimentoState.acompanhar]

    @rx.event
    def remover(self, id_tarefa: str):
        from services.dados import credenciais
        feito = agendados.excluir(id_tarefa, credenciais._ler_matricula())
        self._ler_agenda()
        if not feito:
            return rx.toast.error("Está em execução, não dá para excluir.")
