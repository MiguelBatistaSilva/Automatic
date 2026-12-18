"""
services/agente/ferramentas/sessoes.py — Acesso simultâneo pelo Castiel (18/12).

  consultar_sessao  só leitura, roda na hora (local): onde o usuário está
                    logado (máquina e hora, do .txt da pasta de perfis) e se a
                    máquina responde na rede.
  liberar_sessao    cartão → Confirmar/Simular: desliga a máquina da sessão
                    (se responder) e apaga o .txt — o procedimento da equipe.

Só no Castiel (decisão dele, 18/12). Desligar mesmo, não reiniciar.
Serviço em services/sessao_unica.py; roda com o login do Windows de quem
abriu o Jarvis/bot, como o AD.
"""

import dataclasses
import re

from services import sessao_unica as su
from services.agente.ferramentas.base import Acao, Ferramenta, _lista
from services.agente.ferramentas.ad import _quem
from services.agente.sessao import Resultado, Sessao


def _logins(args: dict) -> tuple[list[str], list[str]]:
    itens = _lista(args.get("usuarios"))
    validos = list(dict.fromkeys(l for l in (su.login_valido(i) for i in itens) if l))
    invalidos = [i for i in itens if not su.login_valido(i)]
    return validos, invalidos


def _situacao(s: su.SessaoUsuario, ligadas: "dict[str, bool] | None" = None) -> str:
    """Uma linha por usuário; com várias sessões (formato MÁQUINA.txt), todas.
    `ligadas`: {máquina: responde} — None = não testou a rede."""
    if not s.tem_pasta:
        return (f"{s.login}: sem pasta de perfil (não é usuário de sessão única, "
                "ou a matrícula está errada)")
    if not s.logado:
        return f"{s.login}: sem sessão registrada (já está liberado)"
    partes = []
    for r in s.ativos:
        if not r.maquina:
            partes.append("arquivo de sessão vazio, sem a máquina (ainda bloqueia o login)")
            continue
        rede = ""
        if ligadas is not None:
            rede = " · LIGADA" if ligadas.get(r.maquina) else " · não responde"
        partes.append(r.maquina + (f" desde {r.quando}" if r.quando else "") + rede)
    mais = f" ({len(partes)} sessões)" if len(partes) > 1 else ""
    return f"{s.login}: logado em " + "; ".join(partes) + mais


_RE_ESTACAO = re.compile(r"\d{5,7}$")


def _estacao(r: "su.Registro") -> bool:
    """Só desliga ESTAÇÃO DE TRABALHO (18/12): o nome termina no tombo
    (C019CATEN294676) e não está na faixa dos servidores (10.1.1.x). A
    varredura achou sessão em TJPTP02 (10.1.1.144) — servidor não se desliga."""
    return bool(_RE_ESTACAO.search(r.maquina)) and not r.ip.startswith("10.1.1.")


def _rede(s: su.SessaoUsuario) -> dict[str, bool]:
    return {r.maquina: su.responde(r.maquina) for r in s.ativos if r.maquina}


def _local_consultar(args: dict) -> str:
    logins, invalidos = _logins(args)
    if not logins:
        return "Falta a matrícula (ou CPF) do usuário. Pergunte."
    saida = []
    for l in logins:
        try:
            s = su.ler(l)
        except su.ErroSessao as e:
            return f"Não consegui consultar a sessão: {e}"
        saida.append(_situacao(s, _rede(s)))
    saida += [f"{i}: matrícula inválida" for i in invalidos]
    return "\n".join(saida)


def _prep_liberar(args: dict) -> "Acao | str":
    logins, invalidos = _logins(args)
    if not logins:
        return "Falta a matrícula (ou CPF) do usuário. Pergunte."
    usar, fora, linhas = [], [f"{i}: matrícula inválida" for i in invalidos], []
    for l in logins:
        try:
            s = su.ler(l)
        except su.ErroSessao as e:
            return f"Não consegui consultar a sessão: {e}"
        if not s.logado:
            fora.append(_situacao(s))
            continue
        ligadas = _rede(s)
        estacoes = {r.maquina for r in s.ativos if r.maquina and _estacao(r)}
        desligar = [m for m, liga in ligadas.items() if liga and m in estacoes]
        nao_desligo = [m for m, liga in ligadas.items() if liga and m not in estacoes]
        usar.append({**dataclasses.asdict(s), "desligar": desligar})
        partes = []
        if desligar:
            partes.append(f"DESLIGAR {', '.join(desligar)}")
        if nao_desligo:
            partes.append(f"NÃO desligo {', '.join(nao_desligo)} (não parece estação de "
                          "trabalho: confira à mão)")
        if not desligar and not nao_desligo:
            partes.append("máquina não responde")
        linhas.append(_situacao(s, ligadas) + " → " + "; ".join(partes)
                      + "; apagar o arquivo de sessão")
    if not usar:
        return "Nada a liberar: " + "; ".join(fora) + ". Avise o técnico."
    aviso = ""
    if any(u["desligar"] for u in usar):
        aviso = ("A máquina LIGADA é desligada na hora, SEM salvar nada: se alguém "
                 "estiver usando, perde o que não salvou.")
    if fora:
        aviso = " ".join(x for x in (aviso, "Fora: " + "; ".join(fora) + ".") if x)
    return Acao(ferramenta="liberar_sessao", args={"sessoes": usar},
                titulo="Liberar acesso simultâneo", linhas=linhas,
                escreve=True, pode_simular=True, assyst=False, aviso=aviso)


def _exec_liberar(a: dict, s: Sessao) -> Resultado:
    quem = _quem(s)
    linhas, n_ok = [], 0
    for d in a.get("sessoes") or []:
        desligar = d.pop("desligar", [])
        sess = su.SessaoUsuario(d["login"], d.get("tem_pasta", True),
                                [su.Registro(**r) for r in d.get("registros") or []])
        if s.modo_teste:
            feito = (f"desligaria {', '.join(desligar)} e apagaria o arquivo" if desligar
                     else "apagaria o arquivo")
            linhas.append(f"- ✅ {sess.login} — simulado: {feito} (nada alterado)")
            n_ok += 1
            continue
        passos = []
        try:
            # Confere de novo na hora: o cartão pode ter ficado parado.
            for maquina in desligar:
                if su.responde(maquina):
                    su.desligar(maquina)
                    passos.append(f"{maquina} desligada")
            su.apagar(sess)
            passos.append("arquivo apagado")
            su.registrar(sess, "liberar_sessao", True, "; ".join(passos), quem)
            linhas.append(f"- ✅ {sess.login} — " + ", ".join(passos))
            n_ok += 1
        except su.ErroSessao as e:
            # Desligar falhou: NÃO apaga (o procedimento é desligar e depois apagar).
            su.registrar(sess, "liberar_sessao", False, str(e), quem)
            feito = (", ".join(passos) + "; ") if passos else ""
            linhas.append(f"- ❌ {sess.login} — {feito}{e}")
    sufixo = " (simulação, nada alterado)" if s.modo_teste else ""
    total = len(a.get("sessoes") or [])
    return Resultado("\n".join([f"**Liberar acesso simultâneo{sufixo}** — {n_ok} de {total}."]
                               + linhas), ok=n_ok == total)


_USUARIOS = {"type": "array", "items": {"type": "string"},
             "description": "Matrícula do usuário (ou CPF, se for o login dele)."}

FERRAMENTAS: list[Ferramenta] = [
    Ferramenta(
        "consultar_sessao",
        "ACESSO SIMULTÂNEO (só leitura): em que máquina o usuário está logado "
        "(sessão única do TJ), desde quando e se a máquina responde na rede.",
        {"type": "object", "properties": {"usuarios": _USUARIOS}},
        preparar=lambda a: "", local=_local_consultar, dominio="maquinas",
    ),
    Ferramenta(
        "liberar_sessao",
        "ACESSO SIMULTÂNEO: libera o usuário que não consegue logar porque está "
        "logado em outra máquina — desliga essa máquina (se estiver ligada) e "
        "apaga o arquivo de sessão. O técnico confirma no cartão.",
        {"type": "object", "properties": {"usuarios": _USUARIOS},
         "required": ["usuarios"]},
        preparar=_prep_liberar, executar=_exec_liberar, dominio="maquinas",
    ),
]
