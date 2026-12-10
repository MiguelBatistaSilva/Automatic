"""
state/active_directory_state.py — Back-end da página Active Directory (07/12).

O técnico cola os tombos, a tela lista as máquinas do AD que têm o tombo no
nome, ele marca e escolhe: mover para Maquinas Desabilitadas ou excluir. Toda
ação passa por um pop-up de confirmação. A conversa com o AD fica em
services/active_directory.py.
"""

import asyncio
import dataclasses

import reflex as rx

from services import active_directory as ad
from state.flow_runner import FlowRunnerState

# 07/12: opções do "Mover para" (chave de ad.DESTINOS → texto na tela).
DESTINOS = {chave: ad.nome_destino(chave) for chave in ad.DESTINOS}


@dataclasses.dataclass
class LinhaAD:
    tombo: str
    nome: str
    dn: str
    ou: str
    so: str
    ultimo_logon: str
    desabilitada: bool
    status: str = ""
    erro: bool = False


class ActiveDirectoryState(FlowRunnerState, rx.State):
    entrada: str = ""
    linhas: list[LinhaAD] = []
    marcados: list[str] = []          # dn
    nao_achados: list[str] = []
    # 08/12: Desabilitadas não aparecem na tabela (não servem para a equipe;
    # ficam no AD por registro do time do Windows). Só o aviso abaixo da busca.
    so_desabilitadas: list[str] = []     # tombos sem nenhuma máquina ativa
    desabilitadas_ocultas: list[str] = []  # tombos com máquina em Desabilitadas não mostrada
    buscando: bool = False
    acao_pendente: str = ""           # "mover" | "excluir" | "" (pop-up fechado)
    destino: str = "desabilitadas"    # chave de DESTINOS (o "Mover para")

    @rx.var
    def titulo_confirmacao(self) -> str:
        if self.acao_pendente == "mover":
            return f"Mover para {DESTINOS.get(self.destino, '')}"
        return "Excluir do AD" if self.acao_pendente == "excluir" else ""

    @rx.event
    def set_destino(self, v: str):
        if v in DESTINOS:
            self.destino = v

    @rx.var
    def nomes_marcados(self) -> list[str]:
        return [l.nome for l in self.linhas if l.dn in self.marcados]

    @rx.event
    def set_entrada(self, v: str):
        self.entrada = v

    @rx.event
    def limpar(self):
        self.entrada = ""
        self.linhas, self.marcados, self.nao_achados = [], [], []
        self.so_desabilitadas, self.desabilitadas_ocultas = [], []

    @rx.event(background=True)
    async def buscar(self):
        async with self:
            if self.buscando or self.rodando:
                return
            tombos = ad.tombos_do_texto(self.entrada)
            # 10/12: sem tombo, o texto pode ser o prefixo da unidade (FCB13CRIM).
            prefixo = "" if tombos else ad.prefixo_valido(self.entrada)
            if tombos or prefixo:
                self.buscando = True
        if not (tombos or prefixo):
            yield rx.toast.error("Cole ao menos um tombo ou o prefixo da unidade (ex.: FCB13CRIM).")
            return
        yield
        try:
            if prefixo:
                maquinas = await asyncio.to_thread(ad.buscar_por_prefixo, prefixo)
                nao = []
            else:
                maquinas, nao = await asyncio.to_thread(ad.buscar, tombos)
        except ad.ErroAD as e:
            async with self:
                self.buscando = False
            yield rx.toast.error(f"AD: {e}")
            return
        async with self:
            self.buscando = False
            ativas = [m for m in maquinas if not m.desabilitada]
            com_ativa = {m.tombo for m in ativas}
            desab = [m.tombo for m in maquinas if m.desabilitada and m.tombo]
            self.linhas = [LinhaAD(m.tombo, m.nome, m.dn, m.ou, m.so, m.ultimo_logon,
                                   m.desabilitada) for m in ativas]
            self.marcados = []
            self.nao_achados = nao
            self.so_desabilitadas = list(dict.fromkeys(t for t in desab if t not in com_ativa))
            self.desabilitadas_ocultas = list(dict.fromkeys(t for t in desab if t in com_ativa))
        yield rx.toast.info(f"{len(ativas)} máquina(s) ativa(s) com o prefixo {prefixo}." if prefixo
                            else f"{len(ativas)} máquina(s) ativa(s) para {len(tombos)} tombo(s).")

    @rx.event
    def alternar(self, dn: str):
        self.marcados = ([d for d in self.marcados if d != dn] if dn in self.marcados
                         else self.marcados + [dn])

    @rx.event
    def pedir(self, acao: str):
        if not self.marcados:
            return rx.toast.error("Marque ao menos uma máquina.")
        self.acao_pendente = acao

    @rx.event
    def cancelar(self):
        self.acao_pendente = ""

    @rx.event
    def ao_abrir_fechar(self, aberto: bool):
        if not aberto:   # Esc ou clique fora do pop-up
            self.acao_pendente = ""

    async def _on_evento(self, kind, payload):
        if kind != "linha":
            return
        dn, status, erro, mudou = payload   # mudou: {dn, ou, desabilitada} após mover
        async with self:
            self.linhas = [dataclasses.replace(l, status=status, erro=erro, **mudou)
                           if l.dn == dn else l for l in self.linhas]

    @rx.event(background=True)
    async def confirmar(self):
        async with self:
            acao, destino = self.acao_pendente, self.destino
            self.acao_pendente = ""
            if self.rodando or acao not in ("mover", "excluir"):
                return
            titulo = f"Mover para {DESTINOS[destino]}" if acao == "mover" else "Excluir do AD"
            alvos = [ad.Maquina(l.tombo, l.nome, l.dn, l.ou, l.so, l.ultimo_logon, True,
                                l.desabilitada)
                     for l in self.linhas if l.dn in self.marcados]
            self.logs = []
            self.rodando = True

        def worker(log, emit):
            log(f"{titulo}: {len(alvos)} máquina(s)...", "status")
            ok = 0
            for m in alvos:
                try:
                    mudou = {}
                    if acao == "mover":
                        ad.mover(m, destino)
                        status = f"✅ Movida para {DESTINOS[destino]}"
                        # o DN muda junto com a OU: a linha passa a apontar o novo
                        mudou = {"dn": f"CN={m.nome},{ad.DESTINOS[destino]}",
                                 "ou": DESTINOS[destino],
                                 "desabilitada": destino == "desabilitadas"}
                    else:
                        ad.excluir(m)
                        status = "✅ Excluída"
                    ok += 1
                    log(f"{m.nome}: {status[2:].lower()}.", "success")
                    emit("linha", (m.dn, status, False, mudou))
                except ad.ErroAD as e:
                    log(f"{m.nome}: {e}", "error")
                    emit("linha", (m.dn, f"❌ {e}", True, {}))
            log(f"Fim: {ok} de {len(alvos)}.", "success" if ok == len(alvos) else "error")

        try:
            async for _ in self._rodar_sync(worker, on_evento=self._on_evento):
                yield
        finally:
            async with self:
                self.rodando = False
                self.marcados = []
        yield rx.toast.success("Concluído. Veja o Registro de Execução.")
