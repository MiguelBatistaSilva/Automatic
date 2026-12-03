"""
services/fluxos/flow_corrigir_chamado_pw.py — Corrige campos de um chamado JÁ
SALVO (30/10): Edifício e Item B, o que o técnico confere ao pegar o chamado
(ver services/agente/triagem.py). Usado pelo Assistente antes de resolver ou
aplicar base, e sozinho ("corrige o chamado X").

Reconhecimento em simulação (30/10, S2503433, nada salvo):
  - A tela do chamado usa os MESMOS ids da tela de Requisição
    (`ManageEventForm_<P>_building_textNode`...), então os preenchimentos do
    flow_requisicao_pw servem aqui. O prefixo varia (EC119 nesse dia) e pode
    haver mais de um formulário no DOM: vale o que tem o Edifício VISÍVEL.
  - ITEM B: com o Produto B em "A ser definido", o '*tombo' NÃO acha nada
    (a busca fica presa a esse Produto). Limpando o Produto B antes (o Item B
    vai junto), '*332154' resolveu sozinho. Não achou (ou vários itens) ->
    03/12: NÃO cai para IC NÃO LOCALIZADO; recarrega sem salvar, mantém o Item
    B atual e avisa (o Edifício, se pedido, é corrigido sozinho).
  - EDIFÍCIO por último: trocar Produto apaga o Item e, segundo o usuário,
    pode devolver o Edifício para "Por definir". Hoje o Produto não é mexido,
    mas a ordem já fica certa.
  - Salvar = '#btlogEvent' (o mesmo do Desmembramento). A confirmação é o
    sinal real: reabre o chamado e confere os campos gravados.

modo_teste: preenche, NÃO salva e recarrega a página para descartar.
"""

import time

from services.assyst.browser_pw import _aguardar_pagina_assentar, _navegar_para_chamado_pw
from services.fluxos.flow_requisicao_pw import (
    _ITEM_B_NAO_LOCALIZADO, _preencher_item_b, _valor_de, selecionar_lookup,
)
from services.regras.requisicao_campos import POR_CHAVE, descobrir_prefixos, id_campo

_SEL_SALVAR = "#btlogEvent"


def _prefixo(page, timeout_s: float = 15.0) -> str | None:
    """Prefixo do formulário do chamado aberto (o que tem o Edifício visível)."""
    fim = time.monotonic() + timeout_s
    while time.monotonic() < fim:
        for p in descobrir_prefixos(page):
            if page.locator(f"{id_campo(p, POR_CHAVE['edificio'])}:visible").count():
                return p
        page.wait_for_timeout(300)
    return None


def item_b_ja_certo(atual: str, alvo: str) -> bool:
    """O Item B já atende ao pedido? '*332154' casa com 'FJE06JECC332154'. IC
    NÃO LOCALIZADO nunca passa por cima de um item de verdade."""
    atual = (atual or "").strip()
    if alvo.startswith("*"):
        return bool(atual) and alvo.lstrip("*") in atual
    if alvo == _ITEM_B_NAO_LOCALIZADO:
        return bool(atual)
    return atual.lower() == alvo.lower()


def _limpar_produto_b(page, log, prefixo) -> None:
    campo = POR_CHAVE["produto_b"]
    caixa = page.locator(id_campo(prefixo, campo)).first
    caixa.click()
    caixa.press("Control+a")
    caixa.press("Delete")
    caixa.press("Tab")
    # O Assyst limpa o Item B junto; espera isso acontecer antes de digitar.
    fim = time.monotonic() + 5
    while time.monotonic() < fim and _valor_de(page, prefixo, POR_CHAVE["item_b"]):
        page.wait_for_timeout(200)
    page.wait_for_timeout(800)
    log("Produto B limpo (senão o *tombo não é encontrado).", "info")


def _e_item_de_verdade(valor: str) -> bool:
    v = (valor or "").strip()
    return bool(v) and v.upper() != _ITEM_B_NAO_LOCALIZADO


class _ItemBNaoAchado(Exception):
    """O tombo não foi achado (ou tem vários itens): o Item B fica como está."""


def _preencher(page, log, prefixo, edificio: str, item_b: str,
               avisos: list | None = None) -> dict:
    """Preenche o que precisa. Devolve {campo: (antes, depois)} do que mudou;
    levanta RuntimeError se um campo não aceitar o valor. `avisos` recebe o
    que não é erro mas o técnico precisa saber."""
    mudou = {}
    if item_b:
        campo = POR_CHAVE["item_b"]
        antes = _valor_de(page, prefixo, campo)
        if item_b_ja_certo(antes, item_b):
            log(f"Item B já está certo ({antes}).", "info")
        else:
            if item_b.startswith("*"):
                _limpar_produto_b(page, log, prefixo)
            varios: list[str] = []
            nao_achado: list[str] = []
            if not _preencher_item_b(page, log, prefixo, campo, item_b, varios, nao_achado):
                if not nao_achado:
                    raise RuntimeError(f"o Item B não aceitou {item_b!r}")
                # 03/12 (decisão dele): tombo não achado ou com VÁRIOS itens no
                # Assyst não troca nada — nem por IC NÃO LOCALIZADO. Mantém o
                # Item B atual e avisa; quem chama recarrega sem salvar (o
                # Produto B foi limpo) e, se houver, corrige só o Edifício.
                tombo = item_b.lstrip("*")
                atual = antes or "vazio"
                if varios:
                    msg = (f"tombo {tombo} tem {len(varios)} itens no Assyst "
                           f"({', '.join(varios)}): escolha na mão; mantive o "
                           f"Item B atual ({atual})")
                else:
                    msg = (f"tombo {tombo} não localizado no Assyst; mantive o "
                           f"Item B atual ({atual})")
                log(msg[0].upper() + msg[1:] + ".", "info")
                raise _ItemBNaoAchado(msg)
            depois = _valor_de(page, prefixo, campo)
            if depois != antes:
                mudou["Item B"] = (antes, depois)
    if edificio:
        campo = POR_CHAVE["edificio"]
        antes = _valor_de(page, prefixo, campo)
        if not selecionar_lookup(page, log, prefixo, campo, edificio):
            raise RuntimeError(f"o Edifício não aceitou {edificio!r}")
        depois = _valor_de(page, prefixo, campo)
        if depois.lower() != edificio.lower():
            raise RuntimeError(f"o Edifício ficou {depois!r}, não {edificio!r}")
        if depois != antes:
            mudou["Edifício"] = (antes, depois)
    return mudou


def _dialogo_visivel(page) -> str:
    try:
        d = page.locator(".dijitDialog:visible")
        return d.first.inner_text(timeout=1000).strip()[:300] if d.count() else ""
    except Exception:
        return ""


def corrigir_chamado(page, log, numero: str, edificio: str = "", item_b: str = "",
                     modo_teste: bool = False) -> tuple[bool, dict]:
    """(ok, info). info: 'mudou' {rótulo: (antes, depois)}, 'erro', 'simulado'.
    ok=True também quando não havia nada a mudar."""
    info: dict = {"mudou": {}}
    if not _navegar_para_chamado_pw(page, numero, log):
        return False, {**info, "erro": "não consegui abrir o chamado"}
    prefixo = _prefixo(page)
    if not prefixo:
        return False, {**info, "erro": "a tela do chamado não carregou os campos"}

    avisos: list[str] = []
    try:
        try:
            info["mudou"] = _preencher(page, log, prefixo, edificio, item_b, avisos)
        except _ItemBNaoAchado as e:
            avisos.append(str(e))
            page.reload()  # descarta o Produto B limpo e a busca fechada
            _aguardar_pagina_assentar(page)
            info["mudou"] = {}
            if edificio:   # o Edifício ainda vale: corrige só ele
                prefixo = _prefixo(page)
                if not prefixo:
                    return False, {**info, "aviso": "; ".join(avisos),
                                   "erro": "a tela do chamado não recarregou os campos"}
                info["mudou"] = _preencher(page, log, prefixo, edificio, "", avisos)
    except RuntimeError as e:
        page.reload()  # descarta o que ficou pela metade
        _aguardar_pagina_assentar(page)
        return False, {**info, "erro": str(e)}
    if avisos:
        info["aviso"] = "; ".join(avisos)

    if not info["mudou"]:
        if not avisos:
            log(f"{numero}: nada a corrigir.", "success")
        page.reload()  # o Produto B pode ter sido limpo na tentativa do tombo
        _aguardar_pagina_assentar(page)
        return True, info

    if modo_teste:
        log(f"{numero}: correção preenchida e NÃO salva (simulação).", "success")
        page.reload()
        _aguardar_pagina_assentar(page)
        return True, {**info, "simulado": True}

    try:
        page.click(_SEL_SALVAR, timeout=20000)
    except Exception as e:
        return False, {**info, "erro": f"não consegui clicar em Salvar: {e}"}
    _aguardar_pagina_assentar(page)
    page.wait_for_timeout(1500)
    dialogo = _dialogo_visivel(page)
    if dialogo:
        # Nada é clicado num diálogo desconhecido: o técnico vê e decide.
        return False, {**info, "erro": f"o Assyst abriu um aviso ao salvar: {dialogo}"}

    # Sinal real: reabre e confere o que ficou gravado.
    if not _navegar_para_chamado_pw(page, numero, log) or not (prefixo := _prefixo(page)):
        return False, {**info, "erro": "salvei, mas não consegui reabrir para conferir"}
    # Confere contra o que ficou NA TELA antes de salvar (o '*tombo' pode ter
    # virado IC NÃO LOCALIZADO, e isso não é falha).
    chaves = {"Edifício": "edificio", "Item B": "item_b"}
    faltou = [rotulo for rotulo, (_, depois) in info["mudou"].items()
              if _valor_de(page, prefixo, POR_CHAVE[chaves[rotulo]]) != depois]
    if faltou:
        return False, {**info, "erro": f"depois de salvar, {' e '.join(faltou)} não ficou gravado"}
    log(f"{numero}: correção salva e conferida.", "success")
    return True, info


def corrigir_itens_b(pares: list[tuple[str, str]], matricula: str, senha: str,
                     log, ao_terminar=None) -> list[dict]:
    """'Corrigir Item B' do Desmembramento (12/11): para cada (chamado, tombo),
    confere o Item B e corrige para o tombo ('*tombo'). Já certo = pula, então
    rodar de novo é seguro. Devolve [{chamado, tombo, situacao, detalhe}].
    `ao_terminar(indice, situacao)`: chamado a cada chamado terminado — a
    memória do lote anota na hora (16/11). Erro no aviso não para o fluxo."""
    from services.assyst.browser_pw import NavegadorPW, _fazer_login_pw

    res = []
    with NavegadorPW(log) as page:
        if not _fazer_login_pw(page, matricula, senha, log):
            log("Falha no login do Assyst.", "error")
            return [{"chamado": c, "tombo": t, "situacao": "erro",
                     "detalhe": "falha no login"} for c, t in pares]
        for n, (chamado, tombo) in enumerate(pares, 1):
            log(f"--- {n}/{len(pares)}: {chamado} · tombo {tombo} ---", "status")
            try:
                ok, info = corrigir_chamado(page, log, chamado, item_b=f"*{tombo}")
            except Exception as e:
                ok, info = False, {"erro": str(e)}
            if not ok:
                situacao, detalhe = "erro", info.get("erro", "")
            elif info.get("mudou"):
                antes, depois = info["mudou"]["Item B"]
                situacao, detalhe = "corrigido", f"{antes or '(vazio)'} → {depois}"
            elif info.get("aviso"):
                situacao, detalhe = "não corrigido", info["aviso"]
            else:
                situacao, detalhe = "já estava certo", ""
            res.append({"chamado": chamado, "tombo": tombo,
                        "situacao": situacao, "detalhe": detalhe})
            if ao_terminar is not None:
                try:
                    ao_terminar(n - 1, situacao)
                except Exception as e:
                    log(f"Não consegui anotar {chamado} na memória do lote: {e}", "error")

    ok = sum(r["situacao"] in ("corrigido", "já estava certo") for r in res)
    log(f"Fim: {ok} de {len(res)} ok.", "success" if ok == len(res) else "error")
    for r in res:
        log(f"  {r['chamado']} · {r['tombo']} → {r['situacao']}"
            + (f" ({r['detalhe']})" if r["detalhe"] else ""), "info")
    return res
