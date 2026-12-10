"""
pages/active_directory.py — Tela "Active Directory" (07/12).

Cola os tombos → lista as máquinas do AD com o tombo no nome → marca → move
para Maquinas Desabilitadas ou exclui (sempre com confirmação). Back-end em
state/active_directory_state.py e services/active_directory.py.
"""

import reflex as rx

from components.botoes import botao_perigo, botao_primario, botao_secundario
from components.form import ALTURA_TEXTAREA
from components.layout import page_layout
from components.log_console import log_console
from state.active_directory_state import DESTINOS, ActiveDirectoryState as S

_TRAVADO = S.rodando | S.buscando


def _linha(l: rx.Var) -> rx.Component:
    return rx.table.row(
        rx.table.cell(rx.checkbox(
            checked=S.marcados.contains(l.dn),
            on_change=lambda _v: S.alternar(l.dn),
            disabled=_TRAVADO,
        )),
        rx.table.cell(l.tombo),
        rx.table.cell(l.nome, font_weight="bold"),
        rx.table.cell(rx.badge(l.ou, color_scheme=rx.cond(l.desabilitada, "gray", "green"))),
        rx.table.cell(l.so),
        rx.table.cell(rx.cond(l.ultimo_logon != "", l.ultimo_logon, "—")),
        rx.table.cell(l.status, color=rx.cond(l.erro, "#DC2626", "#16A34A")),
    )


def _tabela() -> rx.Component:
    titulos = ["", "Tombo", "Máquina", "OU", "Sistema", "Último logon", "Resultado"]
    return rx.table.root(
        rx.table.header(rx.table.row(*[rx.table.column_header_cell(t) for t in titulos])),
        rx.table.body(rx.foreach(S.linhas, _linha)),
        width="100%",
        variant="surface",
    )


def _confirmacao() -> rx.Component:
    return rx.dialog.root(
        rx.dialog.content(
            rx.dialog.title(S.titulo_confirmacao),
            rx.text("Isto altera o Active Directory de verdade. Máquinas:"),
            rx.vstack(rx.foreach(S.nomes_marcados, lambda n: rx.text(n, font_family="monospace")),
                      spacing="0", margin_y="0.5em"),
            rx.cond(S.acao_pendente == "excluir",
                    rx.text("Excluir apaga a conta da máquina (não tem desfazer).",
                            color="#DC2626", size="2")),
            rx.hstack(
                botao_secundario("Cancelar", on_click=S.cancelar),
                rx.cond(S.acao_pendente == "excluir",
                        botao_perigo("Excluir", on_click=S.confirmar),
                        botao_primario("Mover", on_click=S.confirmar)),
                spacing="3", margin_top="1em", justify="end",
            ),
        ),
        open=S.acao_pendente != "",
        on_open_change=S.ao_abrir_fechar,
    )


def active_directory_page() -> rx.Component:
    conteudo = rx.vstack(
        rx.heading("Active Directory", size="6"),
        rx.text(
            "Cole os tombos (um por linha ou separados por vírgula) ou o prefixo da unidade "
            "(ex.: FCB13CRIM). A busca mostra as máquinas do AD que têm o tombo no nome "
            "(ou começam pelo prefixo); marque as máquinas e escolha "
            "para qual OU mover (ex.: Maquinas Desabilitadas) ou excluir. Nada muda sem confirmar.",
            color="#6B7280",
        ),
        rx.text_area(
            placeholder="333029\n315016, 333236\n(ou só o prefixo: FCB13CRIM)",
            value=S.entrada,
            on_change=S.set_entrada,
            height=ALTURA_TEXTAREA,
            width="100%",
            font_family="monospace",
            disabled=_TRAVADO,
        ),
        rx.hstack(
            botao_primario(rx.cond(S.buscando, "Buscando...", "Buscar no AD"),
                           on_click=S.buscar, disabled=_TRAVADO),
            botao_secundario("Limpar", on_click=S.limpar, disabled=_TRAVADO),
            spacing="3",
        ),
        rx.cond(
            S.nao_achados.length() > 0,
            rx.text("Sem máquina no AD: ", S.nao_achados.join(", "), color="#B45309", size="2"),
        ),
        # 08/12: Desabilitadas ficam fora da tabela; só o aviso.
        rx.cond(
            S.so_desabilitadas.length() > 0,
            rx.text("Só em Maquinas Desabilitadas (nenhuma máquina ativa): ",
                    S.so_desabilitadas.join(", "), color="#B45309", size="2"),
        ),

        # 07/12: as ações só aparecem depois da busca, abaixo da tabela, e só
        # liberam com alguma máquina marcada.
        rx.cond(
            S.linhas.length() > 0,
            rx.vstack(
                _tabela(),
                rx.hstack(
                    rx.text(S.linhas.length(), " máquina(s) · ", S.marcados.length(),
                            " marcada(s)", size="2", color="#6B7280"),
                    # 08/12: tombos que também têm nome antigo em Desabilitadas
                    rx.cond(
                        S.desabilitadas_ocultas.length() > 0,
                        rx.text("· Em Desabilitadas: ", S.desabilitadas_ocultas.join(", "),
                                size="2", color="#6B7280"),
                    ),
                    rx.spacer(),
                    rx.text("Mover para", size="2"),
                    rx.select.root(
                        rx.select.trigger(),
                        rx.select.content(*[rx.select.item(nome, value=chave)
                                            for chave, nome in DESTINOS.items()]),
                        value=S.destino,
                        on_change=S.set_destino,
                        disabled=_TRAVADO,
                    ),
                    botao_secundario("Mover", on_click=S.pedir("mover"),
                                     disabled=_TRAVADO | (S.marcados.length() == 0)),
                    botao_perigo("Excluir", on_click=S.pedir("excluir"),
                                 disabled=_TRAVADO | (S.marcados.length() == 0)),
                    spacing="3",
                    align="center",
                    width="100%",
                    wrap="wrap",
                ),
                spacing="2",
                width="100%",
            ),
        ),
        rx.heading("Registro de Execução", size="4", margin_top="0.5em"),
        log_console(S.logs),
        _confirmacao(),
        spacing="4",
        width="100%",
    )
    return page_layout(conteudo)
