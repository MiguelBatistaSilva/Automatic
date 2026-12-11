"""
pages/sentry.py — Tela "Sentry Mode" (02/12).

Varre a fila 2N CATI FCB e lista o que dá para corrigir nos campos (Edifício
"Por definir" e Item B pelo tombo). Nada é corrigido sozinho: o técnico marca e
manda corrigir. Back-end em state/sentry_state.py e services/sentry.py.
Botões em inglês (pedido dele, 02/12).
"""

import reflex as rx

from components.botoes import botao_primario, botao_secundario
from components.layout import page_layout
from components.log_console import log_console
from services.sentry import FILA, INTERVALO_MIN
from state.sentry_state import SentryState

_TRAVADO = SentryState.rodando | SentryState.ocupado


def _celulas(l: rx.Var) -> list[rx.Component]:
    return [
        rx.table.cell(l.chamado, font_weight="bold"),
        # 11/12: a seção ajuda a conferir o Edifício na correção manual.
        rx.table.cell(rx.text(rx.cond(l.secao != "", l.secao, "—"), size="1"),
                      max_width="260px"),
        rx.table.cell(rx.cond(l.edificio != "", l.edificio, "—")),
        rx.table.cell(rx.cond(l.item_b != "", l.item_b, "—")),
        rx.table.cell(rx.text(l.motivo, size="1",
                              color=rx.cond(l.confirmar, "#B45309", "#6B7280"))),
        rx.table.cell(
            l.status,
            color=rx.cond(l.erro, "#DC2626", "#16A34A"),
        ),
    ]


def _linha(l: rx.Var) -> rx.Component:
    return rx.table.row(
        rx.table.cell(rx.checkbox(
            checked=SentryState.marcados.contains(l.chamado),
            on_change=lambda _v: SentryState.alternar(l.chamado),
            disabled=_TRAVADO,
        )),
        *_celulas(l),
    )


def _linha_feita(l: rx.Var) -> rx.Component:
    return rx.table.row(*_celulas(l))


def _tabela(linhas, linha, marcar: bool) -> rx.Component:
    titulos = ["Chamado", "Seção", "Edifício", "Item B", "Por quê", "Resultado"]
    return rx.table.root(
        rx.table.header(rx.table.row(
            *([rx.table.column_header_cell("")] if marcar else []),
            *[rx.table.column_header_cell(t) for t in titulos],
        )),
        rx.table.body(rx.foreach(linhas, linha)),
        width="100%",
        variant="surface",
    )


def _barra() -> rx.Component:
    """02/12: abas à esquerda e todos os botões juntos à direita, sobre a tabela."""
    return rx.hstack(
        rx.segmented_control.root(
            rx.segmented_control.item(
                f"To fix ({SentryState.linhas.length()})", value="fix"),
            rx.segmented_control.item(
                f"Done ({SentryState.feitas.length()})", value="done"),
            value=SentryState.aba,
            on_change=SentryState.set_aba,
        ),
        rx.spacer(),
        rx.text(SentryState.info, size="2", color="#6B7280"),
        rx.button(   # 03/12: botão igual ao Sentry Mode do Iniciar Atendimento
            rx.icon("shield", size=16),
            rx.cond(SentryState.auto_ligado,
                    f"Sentry Mode: on ({INTERVALO_MIN} min)", f"Sentry Mode ({INTERVALO_MIN} min)"),
            on_click=SentryState.alternar_auto(~SentryState.auto_ligado),
            variant=rx.cond(SentryState.auto_ligado, "solid", "soft"),
            color_scheme=rx.cond(SentryState.auto_ligado, "green", "gray"),
            cursor="pointer",
            title=SentryState.auto_info,
        ),
        rx.cond(
            SentryState.aba == "fix",
            rx.hstack(
                botao_secundario("Select all", on_click=SentryState.marcar_todos,
                                 disabled=_TRAVADO),
                botao_primario("Fix selected", on_click=SentryState.corrigir,
                               disabled=_TRAVADO, color_scheme="blue"),
                spacing="2",
            ),
        ),
        botao_secundario("Refresh", on_click=SentryState.carregar),
        spacing="3",
        align="center",
        wrap="wrap",
        width="100%",
    )


def sentry_page() -> rx.Component:
    conteudo = rx.vstack(
        rx.heading("Sentry Mode", size="6"),
        rx.text(
            f"Confere os campos dos chamados da fila {FILA}. Só entra na lista o que tem "
            "correção certa: Edifício \"Por definir\" com sugestão pela seção e Item B "
            "vazio ou IC NÃO LOCALIZADO com um tombo na descrição. Nada é corrigido "
            "sem você marcar e clicar em Fix selected.",
            color="#6B7280",
        ),
        rx.vstack(
            _barra(),
            rx.cond(
                SentryState.aba == "done",
                rx.vstack(
                    rx.text("Corrigidos pelo Fix selected. Saem daqui na próxima "
                            "varredura.", size="2", color="#6B7280"),
                    _tabela(SentryState.feitas, _linha_feita, marcar=False),
                    spacing="2",
                    width="100%",
                ),
                _tabela(SentryState.linhas, _linha, marcar=True),
            ),
            spacing="2",
            width="100%",
        ),
        rx.heading("Registro de Execução", size="4", margin_top="0.5em"),
        log_console(SentryState.logs),
        spacing="4",
        width="100%",
    )
    return page_layout(conteudo)
