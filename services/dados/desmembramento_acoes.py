"""
services/dados/desmembramento_acoes.py — Modelos do Desmembramento "Por ação"
(16/12).

O padrão vem de services/agente/conhecimento/chamados/desmembramento_por_acao.md
(formato descrito no próprio arquivo): tipos (`##`, ex.: "Baixa de Imagem"),
cada um com as suas ações (`###`), cada ação com a Base de Conhecimento e a
descrição do chamado filho.

O .md é o PADRÃO (vem com o Jarvis). O botão "Editar" da página grava a
edição no banco local desta máquina (app_config 'desmembramento_acoes',
%LOCALAPPDATA%: o update não apaga), por tipo; "Voltar ao padrão" descarta.
Qualquer técnico edita (decisão dele, 16/12). Mudar o padrão de todos = editar
o .md e publicar.
"""

import dataclasses
from pathlib import Path

_CHAVE = "desmembramento_acoes"
ARQUIVO = (Path(__file__).resolve().parent.parent / "agente" / "conhecimento"
           / "chamados" / "desmembramento_por_acao.md")


@dataclasses.dataclass
class Acao:
    nome: str
    base: str
    descricao: str


def ler_arquivo(arquivo: Path = ARQUIVO) -> dict[str, list[Acao]]:
    """O padrão: {tipo: [Acao]} na ordem do .md. Arquivo ausente = {}."""
    try:
        linhas = arquivo.read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}
    tipos: dict[str, list[Acao]] = {}
    tipo = None
    acao = None
    na_descricao = False
    desc: list[str] = []

    def fechar():
        nonlocal acao, desc
        if acao is not None and tipo is not None:
            while desc and not desc[-1].strip():
                desc.pop()
            acao.descricao = "\n".join(desc)
            tipos[tipo].append(acao)
        acao, desc = None, []

    for l in linhas:
        if l.startswith("## "):
            fechar()
            tipo = l[3:].strip()
            tipos.setdefault(tipo, [])
            na_descricao = False
        elif l.startswith("### "):
            fechar()
            acao = Acao(l[4:].strip(), "", "")
            na_descricao = False
        elif acao is None:
            continue
        elif l.startswith("- base:"):
            acao.base = l[len("- base:"):].strip()
            na_descricao = False
        elif l.startswith("- descrição:"):
            na_descricao = True
            resto = l[len("- descrição:"):].strip()
            if resto:
                desc.append(resto)
        elif na_descricao:
            desc.append(l[2:] if l.startswith("  ") else l.strip())
    fechar()
    return tipos


def ler() -> dict[str, list[Acao]]:
    """{tipo: [Acao]}: o padrão do .md, com a edição desta máquina por cima."""
    tipos = ler_arquivo()
    for tipo, lista in _editados().items():
        tipos[tipo] = [Acao(**a) for a in lista]
    return tipos


def gravar(tipo: str, acoes: list[Acao]) -> None:
    """Grava a edição de `tipo` NESTA máquina (banco local)."""
    ed = _editados()
    ed[tipo] = [dataclasses.asdict(a) for a in acoes]
    _gravar_editados(ed)


def restaurar(tipo: str) -> None:
    """Descarta a edição desta máquina: volta ao padrão do .md."""
    ed = _editados()
    if ed.pop(tipo, None) is not None:
        _gravar_editados(ed)


def editado(tipo: str) -> bool:
    return tipo in _editados()


def _editados() -> dict:
    import json
    from services.dados import db
    r = db.consultar("SELECT valor FROM app_config WHERE chave = ?", (_CHAVE,))
    try:
        return json.loads(r[0][0]) if r else {}
    except (ValueError, IndexError, TypeError):
        return {}


def _gravar_editados(ed: dict) -> None:
    import json
    from services.dados import db
    with db.transacao() as con:
        con.execute("INSERT OR REPLACE INTO app_config VALUES (?, ?)",
                    (_CHAVE, json.dumps(ed, ensure_ascii=False)))
