"""
Active Directory pelo Castiel (10/12) — consultar, mover de OU, excluir.

Reaproveita services/active_directory.py (o mesmo da página Active Directory
do Jarvis): roda no PowerShell com o login do Windows de quem abriu o app ou
o bot — o AD só deixa o que essa conta pode. Não usa o Assyst (sem login,
sem credencial).

  consultar_ad        só leitura, roda na hora (local): pelos tombos ou pela
                      unidade (prefixo do nome). Mostra só as ATIVAS, como a
                      página; Desabilitadas só como aviso.
  mover_maquina_ad    cartão → Confirmar/Simular → Move-ADObject (DESTINOS).
  excluir_maquina_ad  cartão → Confirmar/Simular → Remove-ADComputer.

Regra da equipe (08/12): máquina em Maquinas Desabilitadas NUNCA sai de lá
(nem move, nem exclui) — o registro serve à equipe do Windows.

Dado de máquina (nome, OU, SO, logon) não é dado pessoal: volta à IA, que
precisa dos nomes para o "move ESSA máquina" da mensagem seguinte.
"""

import dataclasses
import getpass

from services import active_directory as ad
from services.agente.ferramentas.base import Acao, Ferramenta, _lista
from services.agente.sessao import Resultado, Sessao

_MAX_LINHAS = 60   # unidade grande: a resposta não pode virar um livro


def _linha(m: "ad.Maquina") -> str:
    logon = m.ultimo_logon[:10] if m.ultimo_logon else "nunca"
    extra = "" if m.ativa else " · CONTA DESATIVADA"
    return f"{m.nome} · {m.ou} · último logon {logon} · {m.so or 'SO ?'}{extra}"


def _cortar(linhas: list[str]) -> list[str]:
    if len(linhas) <= _MAX_LINHAS:
        return linhas
    return linhas[:_MAX_LINHAS] + [f"... e mais {len(linhas) - _MAX_LINHAS}."]


# --------------------------------------------------------------------------- #
# Consultar
# --------------------------------------------------------------------------- #

def _local_consultar(args: dict) -> str:
    tombos = [t for t in _lista(args.get("tombos")) if t.isdigit()]
    prefixo = ad.prefixo_valido(args.get("prefixo") or "")
    if not tombos and not prefixo:
        if args.get("prefixo"):
            return "Unidade inválida (só letras, números e hífen; ex.: FCB15CRIM)."
        return "Falta o tombo ou a unidade (ex.: FCB15CRIM). Pergunte."
    try:
        return _por_tombos(tombos) if tombos else _por_prefixo(prefixo)
    except ad.ErroAD as e:
        return f"Não consegui consultar o AD: {e}"


def _por_tombos(tombos: list[str]) -> str:
    maquinas, sem = ad.buscar(tombos)
    saida = []
    for t in tombos:
        doT = [m for m in maquinas if m.tombo == t]
        ativas = [m for m in doT if not m.desabilitada]
        desab = [m for m in doT if m.desabilitada]
        if ativas:
            saida += [f"Tombo {t}: {_linha(m)}" for m in ativas]
            if desab:
                saida.append(f"Tombo {t}: também tem nome antigo em Maquinas Desabilitadas "
                             f"({', '.join(m.nome for m in desab)}).")
        elif desab:
            saida.append(f"Tombo {t}: SÓ em Maquinas Desabilitadas "
                         f"({', '.join(m.nome for m in desab)}); nenhuma ativa.")
    saida += [f"Tombo {t}: não está no AD." for t in sem]
    return "\n".join(_cortar(saida))


def _por_prefixo(prefixo: str) -> str:
    u = ad.maquinas_da_unidade(prefixo)
    if not (u.usar or u.sem_logon or u.fora_padrao):
        return f"Nenhuma máquina ativa no AD começando por {prefixo}."
    saida = [f"Unidade {prefixo}: {len(u.usar)} ativa(s) com logon recente."]
    saida += [_linha(m) for m in u.usar]
    if u.sem_logon:
        saida.append(f"Sem logon há mais de {ad.DIAS_SEM_LOGON} dias ({len(u.sem_logon)}):")
        saida += [_linha(m) for m in u.sem_logon]
    if u.fora_padrao:
        saida.append(f"Nome sem tombo no fim ({len(u.fora_padrao)}):")
        saida += [_linha(m) for m in u.fora_padrao]
    return "\n".join(_cortar(saida))


# --------------------------------------------------------------------------- #
# Mover / Excluir
# --------------------------------------------------------------------------- #

def _resolver(itens: list[str]) -> "tuple[list[ad.Maquina], list[str]] | str":
    """Nomes ou tombos → (máquinas a alterar, as que ficam de fora e por quê).
    str = o modelo precisa perguntar (tombo com 2 máquinas, AD fora do ar)."""
    nomes = [n for n in itens if not n.isdigit()]
    tombos = [t for t in itens if t.isdigit()]
    invalidos = [n for n in nomes if not ad.nome_valido(n)]
    try:
        por_nome = ad.buscar_por_nome(nomes)
        por_tombo, sem = ad.buscar(tombos) if tombos else ([], [])
    except ad.ErroAD as e:
        return f"Não consegui consultar o AD: {e}"
    usar, fora = [], [f"{n}: nome inválido" for n in invalidos]
    for n in nomes:
        if n in invalidos:
            continue
        m = por_nome.get(ad.nome_valido(n))
        if m:
            usar.append(m)
        else:
            fora.append(f"{n}: não existe no AD")
    for t in tombos:
        ativas = [m for m in por_tombo if m.tombo == t and not m.desabilitada]
        if len(ativas) > 1:
            return (f"O tombo {t} tem {len(ativas)} máquinas ativas no AD: "
                    f"{', '.join(m.nome for m in ativas)}. Pergunte qual (pelo nome).")
        if ativas:
            usar.append(ativas[0])
        elif t in sem:
            fora.append(f"tombo {t}: não está no AD")
        else:
            fora.append(f"tombo {t}: só em Maquinas Desabilitadas")
    vistos, unicas = set(), []
    for m in usar:
        if m.dn in vistos:
            continue
        vistos.add(m.dn)
        if m.desabilitada:
            fora.append(f"{m.nome}: está em Maquinas Desabilitadas (a equipe não tira de lá)")
        else:
            unicas.append(m)
    return unicas, fora


_DESTINOS_TXT = "; ".join(f"{k} = {ad.nome_destino(k)}" for k in ad.DESTINOS)


def _prep_mover(args: dict) -> "Acao | str":
    itens = _lista(args.get("maquinas"))
    chave = (args.get("destino") or "").strip().lower()
    if not itens:
        return "Falta a máquina (nome ou tombo). Pergunte."
    if chave not in ad.DESTINOS:
        return f"Falta o destino. Os que existem: {_DESTINOS_TXT}. Pergunte qual."
    r = _resolver(itens)
    if isinstance(r, str):
        return r
    usar, fora = r
    destino = ad.nome_destino(chave)
    fora += [f"{m.nome}: já está em {destino}" for m in usar if ad.ja_no_destino(m, chave)]
    usar = [m for m in usar if not ad.ja_no_destino(m, chave)]
    if not usar:
        return "Nada a mover: " + "; ".join(fora) + ". Avise o técnico."
    return Acao(
        ferramenta="mover_maquina_ad",
        args={"maquinas": [dataclasses.asdict(m) for m in usar], "destino": chave},
        titulo=f"Mover no AD para {destino}",
        linhas=[f"{m.nome} · {m.ou} → {destino}" for m in usar],
        escreve=True, pode_simular=True, assyst=False,
        aviso=("Fora: " + "; ".join(fora)) if fora else "")


def _prep_excluir(args: dict) -> "Acao | str":
    itens = _lista(args.get("maquinas"))
    if not itens:
        return "Falta a máquina (nome ou tombo). Pergunte."
    r = _resolver(itens)
    if isinstance(r, str):
        return r
    usar, fora = r
    if not usar:
        return "Nada a excluir: " + "; ".join(fora) + ". Avise o técnico."
    aviso = ("Excluir NÃO tem volta: a conta some do AD. Para guardar o registro, "
             "mova para Maquinas Desabilitadas.")
    if fora:
        aviso += " Fora: " + "; ".join(fora)
    return Acao(
        ferramenta="excluir_maquina_ad",
        args={"maquinas": [dataclasses.asdict(m) for m in usar]},
        titulo="Excluir do AD",
        linhas=[f"{m.nome} · {m.ou} · último logon {m.ultimo_logon[:10] or 'nunca'}"
                for m in usar],
        escreve=True, pode_simular=True, assyst=False, aviso=aviso)


def _quem(s: Sessao) -> str:
    """Para o registro (ad_registro): a conta do Windows que rodou + o técnico."""
    tecnico = s.matricula or (f"telegram {s.chat_id}" if s.chat_id else "")
    return f"{getpass.getuser()} via Castiel" + (f" ({tecnico})" if tecnico else "")


def _rodar(a: dict, s: Sessao, titulo: str, fazer) -> Resultado:
    maquinas = [ad.Maquina(**d) for d in a.get("maquinas") or []]
    linhas, n_ok = [], 0
    for m in maquinas:
        if s.modo_teste:
            linhas.append(f"- ✅ {m.nome} — simulado (nada alterado)")
            n_ok += 1
            continue
        try:
            fazer(m)
            linhas.append(f"- ✅ {m.nome}")
            n_ok += 1
        except ad.ErroAD as e:
            linhas.append(f"- ❌ {m.nome} — {e}")
    sufixo = " (simulação, nada alterado)" if s.modo_teste else ""
    cab = f"**{titulo}{sufixo}** — {n_ok} de {len(maquinas)}."
    return Resultado("\n".join([cab] + linhas), ok=n_ok == len(maquinas))


def _exec_mover(a: dict, s: Sessao) -> Resultado:
    chave = a["destino"]
    return _rodar(a, s, f"Mover no AD para {ad.nome_destino(chave)}",
                  lambda m: ad.mover(m, chave, _quem(s)))


def _exec_excluir(a: dict, s: Sessao) -> Resultado:
    return _rodar(a, s, "Excluir do AD", lambda m: ad.excluir(m, _quem(s)))


_MAQUINAS = {"type": "array", "items": {"type": "string"},
             "description": "Nomes das máquinas no AD (ex.: FCB15CRIM333284) ou tombos."}

FERRAMENTAS: list[Ferramenta] = [
    Ferramenta(
        "consultar_ad",
        "AD (só leitura): máquinas ATIVAS no Active Directory pelos tombos ou "
        "pela unidade (início do nome, ex.: FCB15CRIM): nome, OU, último logon.",
        {"type": "object", "properties": {
            "tombos": {"type": "array", "items": {"type": "string"}},
            "prefixo": {"type": "string", "description": "Unidade, ex.: FCB15CRIM."},
        }},
        preparar=lambda a: "", local=_local_consultar, dominio="maquinas",
    ),
    Ferramenta(
        "mover_maquina_ad",
        "AD: move máquinas para outra OU (o técnico confirma no cartão).",
        {"type": "object", "properties": {
            "maquinas": _MAQUINAS,
            "destino": {"type": "string", "enum": list(ad.DESTINOS),
                        "description": _DESTINOS_TXT},
        }, "required": ["maquinas", "destino"]},
        preparar=_prep_mover, executar=_exec_mover, dominio="maquinas",
    ),
    Ferramenta(
        "excluir_maquina_ad",
        "AD: exclui a conta das máquinas do Active Directory (o técnico confirma).",
        {"type": "object", "properties": {"maquinas": _MAQUINAS},
         "required": ["maquinas"]},
        preparar=_prep_excluir, executar=_exec_excluir, dominio="maquinas",
    ),
]
