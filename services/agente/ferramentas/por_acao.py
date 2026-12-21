"""
services/agente/ferramentas/por_acao.py — Desmembramento "Por ação" (18/12).

O mesmo modo da página Desmembramento: cada tombo ganha um filho POR AÇÃO do
tipo escolhido (ex.: Baixa de Imagem), com a descrição e a base da ação, e o
Item B com o tombo. O fluxo (FluxoPorAcaoPW) e os modelos
(services/dados/desmembramento_acoes.py, com a edição desta máquina) são os
da página; aqui só se monta o cartão e se lê o resultado.

CUIDADO COM O CHECKPOINT: a chave é o número do pai, a MESMA do desmembramento
normal, e a linha é só um índice (tombo × ação). Retomar com outra lista
pularia ou repetiria chamados, então só se retoma o MESMO lote: mesmos tombos
e as ações guardadas quando ele rodou (ver _lote_guardado).
"""

import re

from services.agente.ferramentas.base import (
    Acao, Ferramenta, _lista, _lista_curta, _ok_falha, _sem_acento, normalizar_tombo,
)
from services.agente.ferramentas.bases import (
    _antes_desmembrar, _guardar_lote, _kb_config, _nomes_bases,
    _precisa_ler_desmembrar, _sem_tombos,
)
from services.agente.sessao import CAIU_DE_NOVO, Resultado, Sessao

# O fluxo troca {{Coluna}} pelo valor, com o nome EXATO da coluna.
_COLUNA = "Tombo"
_MARCADOR = re.compile(r"\{\{\s*tombo\s*\}\}", re.I)


def _modelos() -> dict[str, list[dict]]:
    """{tipo: [{nome, base, descricao}]}, com a edição desta máquina."""
    import dataclasses
    from services.dados import desmembramento_acoes as da
    return {t: [dataclasses.asdict(a) for a in acoes] for t, acoes in da.ler().items()}


def _descricao_ferramenta() -> str:
    tipos = "; ".join(f"{t} ({', '.join(a['nome'] for a in acoes)})"
                      for t, acoes in _modelos().items())
    return ("Desmembramento POR AÇÃO: para cada tombo, um chamado filho por ação do "
            "tipo, cada um com a sua descrição e base. Só quando o técnico disser "
            "'por ação' ou pedir um chamado para cada ação; senão, use desmembrar. "
            f"Com o número do pai, chame JÁ. Tipos: {tipos}.")


def _escolher_tipo(dito: str, tipos: list[str]) -> tuple[str, str]:
    """(tipo, erro). Sem dizer: vale o único cadastrado; senão, pergunta."""
    if not tipos:
        return "", "Nenhum tipo de desmembramento por ação cadastrado. Avise o técnico."
    if not dito.strip():
        if len(tipos) == 1:
            return tipos[0], ""
        return "", f"Qual o tipo? Pergunte ao técnico: {', '.join(tipos)}."
    palavras = _sem_acento(dito).split()
    exato = [t for t in tipos if _sem_acento(t) == " ".join(palavras)]
    batem = exato or [t for t in tipos if all(p in _sem_acento(t) for p in palavras)]
    if len(batem) == 1:
        return batem[0], ""
    return "", (f"Tipo '{dito}' não encontrado ou ambíguo. Pergunte ao técnico qual "
                f"destes: {', '.join(tipos)}.")


def _lote_guardado(pai: str, tombos: list[str]) -> dict | None:
    """Os dados da última rodada deste pai, se ela for ESTE lote: por ação,
    com os mesmos tombos (em qualquer ordem). None = é outro lote."""
    from services.agente.ferramentas.lotes import _tombos_do_csv
    from services.dados import checkpoint, memoria_lote

    p = memoria_lote.parametros(pai) or {}
    if p.get("modo") != "acoes" or not p.get("acoes"):
        return None
    guardados = _tombos_do_csv(p.get("csv_texto", ""))
    if not guardados or sorted(guardados) != sorted(tombos):
        return None
    if len(checkpoint.status_linhas(pai)) != len(guardados) * len(p["acoes"]):
        return None
    return {"tombos": guardados, "tipo": p.get("tipo_acoes", ""), "acoes": p["acoes"]}


def montar_cartao(pai: str, tombos: list[str], tipo: str, acoes: list[dict],
                  avisos: "list[str] | None" = None) -> "Acao | str":
    """O cartão, ou a mensagem para a IA se não dá para rodar. Também é o
    caminho do retomar_lote."""
    from bot.services import desmembramento_service as ds

    avisos = list(avisos or [])
    sit = ds.situacao(pai)
    if sit["estado"] in (ds.PENDENTE, ds.CONCLUIDO):
        guardado = _lote_guardado(pai, tombos)
        # Outro tipo com os mesmos tombos também é outro lote.
        if guardado and guardado["tipo"] != tipo:
            guardado = None
        if guardado is None and sit["estado"] == ds.PENDENTE:
            return (f"O {pai} tem OUTRO desmembramento pela metade ({sit['resumo']}), com "
                    "tombos ou ações diferentes; misturar os dois repetiria ou pularia "
                    "chamados. Diga ao técnico para terminar o outro antes (retomar_lote) "
                    "ou descartá-lo pela página Desmembramento (Por ação → Começar do zero).")
        if guardado is None:
            avisos.append(f"O desmembramento anterior do {pai} era outro; \"Refazer do "
                          "zero\" cria os chamados deste cartão e não mexe nos que já existem.")
        else:
            tombos = guardado["tombos"]   # a ordem das linhas do checkpoint
            if guardado["acoes"] != acoes:
                acoes = guardado["acoes"]
                avisos.append("As ações foram editadas depois dessa rodada; valem as de antes.")
        if sit["resumo"]:
            avisos.append(sit["resumo"])

    if not acoes:
        return f"O tipo '{tipo}' não tem ações cadastradas. Avise o técnico."
    prontas = [{**a, "descricao": _MARCADOR.sub("{{%s}}" % _COLUNA, a["descricao"])}
               for a in acoes]
    sobrou = [a["nome"] for a in prontas
              if "{{" in a["descricao"].replace("{{%s}}" % _COLUNA, "")]
    if sobrou:
        # Iria literal para o Assyst: aqui só existe a coluna do tombo.
        return (f"A descrição de {', '.join(sobrou)} usa outra coluna além do tombo. Diga ao "
                "técnico para fazer esse pela página Desmembramento (Por ação), com a planilha.")
    cadastradas = set(_nomes_bases())
    sem_base = [f"{a['nome']} ({a['base'] or 'sem base'})" for a in prontas
                if a["base"] not in cadastradas]
    if sem_base:
        return ("Base não cadastrada nas ações: " + "; ".join(sem_base) + ". Diga ao técnico "
                "para corrigir em Editar, na página Desmembramento (Por ação).")

    total = len(tombos) * len(prontas)
    return Acao(
        ferramenta="desmembrar_por_acao",
        args={"chamado_pai": pai, "tombos": tombos, "tipo": tipo, "acoes": prontas},
        titulo="Desmembramento por ação",
        linhas=[
            f"**Tipo:** {tipo}",
            f"**Chamado pai:** {pai}",
            f"**Filhos:** {total} ({len(tombos)} tombo(s) × {len(prontas)} ações)",
            f"**Tombos:** {_lista_curta(tombos)}",
            "**Ações (cada uma com a sua base):**\n"
            + "\n".join(f"- {a['nome']}: {a['base']}" for a in prontas),
            "**Item B:** o tombo de cada filho",
        ],
        escreve=True,
        checkpoint=sit["estado"],
        aviso=" ".join(avisos),
    )


def _prep(args: dict) -> "Acao | str":
    pai = str(args.get("chamado_pai") or "").strip()
    if not pai:
        return "Falta o número do chamado pai. Pergunte ao técnico."
    modelos = _modelos()
    tipo, erro = _escolher_tipo(str(args.get("tipo") or ""), list(modelos))
    if erro:
        return erro

    ditos = _lista(args.get("tombos"))
    do_ad = not ditos and bool(args.get("_ad_tombos"))
    if do_ad:
        ditos = _lista(args["_ad_tombos"])
    if not ditos:
        pedido = args.get("_pedido")
        return _sem_tombos(args, f' Pedido do chamado: "{pedido}"' if pedido else "")
    try:
        # O Item B é preenchido com '*tombo': só os números servem.
        tombos = _lista([normalizar_tombo(t) for t in ditos])
    except ValueError as e:
        return f"{e} Pergunte ao técnico o tombo certo."

    avisos = []
    if do_ad:
        avisos.append(f"Máquinas ativas no AD ({args['_ad_prefixo']}): "
                      f"{', '.join(args.get('_ad_nomes') or [])}.")
        fora = (args.get("_ad_sem_logon") or []) + (args.get("_ad_fora_padrao") or [])
        if fora:
            avisos.append("Ficaram de fora (sem logon há mais de 60 dias ou nome fora do "
                          f"padrão): {', '.join(fora)}.")
    elif args.get("prefixo"):
        avisos.append("Usei os tombos já informados (seus ou da descrição); o prefixo "
                      f"{args['prefixo']} não foi consultado no AD.")
    do_chamado = _lista(args.get("_tombos_do_chamado"))
    if do_chamado and set(do_chamado) != set(tombos):
        avisos.append("Tombos diferentes dos que estão na descrição do chamado "
                      f"({_lista_curta(do_chamado)}).")
    return montar_cartao(pai, tombos, tipo, modelos[tipo], avisos)


def _exec(a: dict, s: Sessao) -> Resultado:
    """A mesma classe da página, na página da sessão do plano."""
    import pandas as pd
    from bot.services import desmembramento_service as ds
    from services.dados import checkpoint
    from services.fluxos.flow_desmembramento_acoes_pw import FluxoPorAcaoPW
    from services.fluxos.kb_manager_pw import executar_kb_unica_pw

    pai, tombos, acoes = a["chamado_pai"], a["tombos"], a["acoes"]
    # O cartão pode ter ficado velho (ou ir junto de outros passos, com
    # "Confirmar"): sem do zero, o fluxo retomaria o lote ERRADO.
    if (not s.iniciar_do_zero and ds.situacao(pai)["estado"] != ds.NOVO
            and _lote_guardado(pai, tombos) is None):
        return Resultado(f"❌ O {pai} já tem outro desmembramento guardado. Não criei nada: "
                         "peça este sozinho e use \"Refazer do zero\".", ok=False)

    def kb_da(nome_base):
        kb = _kb_config(nome_base)
        return lambda p, l: executar_kb_unica_pw(p, l, kb, voltar_ao_evento=True)

    lista = [(x["nome"], x["descricao"], kb_da(x["base"])) for x in acoes]
    page = s.pagina()
    # Mesmos campos da tela: o "Retomar" do "Meus fluxos" também serve.
    _guardar_lote(pai, {"modo": "acoes", "chamado_pai": pai, "tipo_acoes": a["tipo"],
                        "acoes": acoes, "csv_texto": "\n".join([_COLUNA] + tombos)})
    erro = ""
    try:
        FluxoPorAcaoPW(page, s.matricula, s.senha, s.log, origem="ui").executar(
            df=pd.DataFrame([[t] for t in tombos], columns=[_COLUNA]), coluna_tombo=_COLUNA,
            acoes=lista, numero_chamado=pai, iniciar_do_zero=s.iniciar_do_zero)
    except Exception as e:
        # Pode já ter criado filhos: o relato abaixo não pode se perder.
        erro = str(e)
        s.log(f"O desmembramento parou: {e}", "error")

    estados = {l["index"]: l for l in checkpoint.status_linhas(pai)}
    total, feitos, criar = len(tombos) * len(acoes), 0, 0
    corpo = []
    for i, tombo in enumerate(tombos):
        corpo.append(f"\n**Tombo {tombo}**")
        for j, x in enumerate(acoes):
            l = estados.get(i * len(acoes) + j, {})
            st = l.get("status", "pendente")
            feito = st == "concluido"
            feitos += feito
            criar += st == "pendente"
            extra = "" if feito else " (criado, falta a base)" if st == "salvo" else " (pendente)"
            corpo.append(f"- {_ok_falha(feito)} {x['nome']} → "
                         f"**{l.get('numero_filho') or '—'}**{extra}")
    if erro:
        corpo.append(f"\nParou por erro: {erro}")
    if feitos < total:
        # O fluxo reloga sozinho; se terminou fora, não conseguiu voltar.
        if s.caiu():
            s.parou = True
            corpo.append(f"\n{CAIU_DE_NOVO}")
        if criar:
            corpo.append("\nAntes de retomar, confira no Assyst se algum pendente não chegou "
                         "a ser criado: retomar cria de novo.")
    cab = f"**Desmembramento por ação de {pai}** — {feitos} de {total} concluído(s)."
    return Resultado("\n".join([cab] + corpo), ok=feitos == total)


FERRAMENTAS: list[Ferramenta] = [
    Ferramenta(
        "desmembrar_por_acao",
        _descricao_ferramenta,   # montada na hora: os tipos cadastrados
        {"type": "object", "properties": {
            "chamado_pai": {"type": "string"},
            "tipo": {"type": "string", "description": "O que o técnico disse."},
            "tombos": {"type": "array", "items": {"type": "string"}, "description":
                       "Os que o técnico disse; sem eles, o sistema lê do chamado."},
            "prefixo": {"type": "string", "description":
                        "Como no desmembrar: sem tombos, usa as máquinas ativas do AD."},
        }, "required": ["chamado_pai"]},
        preparar=_prep, executar=_exec,
        antes=_antes_desmembrar, precisa_ler=_precisa_ler_desmembrar,
        dominio="chamados",
    ),
]
