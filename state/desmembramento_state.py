"""
state/desmembramento_state.py — Back-end da página Desmembramento (3 modos).

Modos (mesma semântica do antigo aba_execucao.py do Qt):
  - completo : Criar + Base   -> FluxoCompletoPW
  - criar    : Só Criar (3N)  -> FluxoCriarPW
  - bc       : Só Base        -> FluxoBCPW
  - itom     : Adicionar Itom -> flow_anexo_itom_pw (10/11): anexa ao chamado o
               PDF da tela do Itom da máquina. Sem "Simular" na tela (ele
               tirou, 10/11): anexa de verdade.
  - doc      : Importar documento -> flow_anexo_itom_pw.anexar_documento (10/11):
               o PDF enviado pela tela é anexado a todos os chamados da lista.
  - acoes    : Por ação -> flow_desmembramento_acoes_pw.FluxoPorAcaoPW (16/12):
               cada tombo ganha um filho POR AÇÃO do modelo escolhido (ex.:
               Baixa de Imagem), com a descrição e a base da ação, e o Item B
               com o tombo. Modelos em services/dados/desmembramento_acoes.py.
  - itemb    : Corrigir Item B -> flow_corrigir_chamado_pw.corrigir_itens_b
               (12/11): 'Chamado,tombo'; o Item B vira o tombo. Tombo não
               achado mantém o item.
  Os três têm memória desde 16/11 (services/dados/memoria_lote.py): a mesma
  lista de novo abre o diálogo de checkpoint e o Retomar pula o que já foi
  feito. Cada chamado é anotado na hora (o fluxo avisa por `ao_terminar`).

"Meus fluxos" → Retomar (16/11): `executar` guarda os campos da tela do lote
(memoria_lote.guardar_parametros, pela chave do checkpoint) e
`carregar_lote` os põe de volta e abre o diálogo de checkpoint.

Ponto delicado: o **diálogo de checkpoint**. Um evento background async não pode
parar no meio esperando o clique do usuário; então `iniciar` (evento SYNC) valida e
checa o checkpoint e, se precisar decidir, ABRE o diálogo e para. Os botões do
diálogo disparam `executar(iniciar_do_zero)` em background. Sem checkpoint pendente,
`iniciar` dispara `executar(False)` direto.

Reusa `flow_desmembramento_pw`, `kb_manager_pw`, `checkpoint`, `kb_store` — services
intactos. Não há tabela de resultados: o fluxo é guiado por logs + checkpoint, e
abre o TXT de filhos ao final (os.startfile, na máquina do operador).
"""

import csv
import dataclasses
import io

import reflex as rx

from services.dados.checkpoint import existe_pendente, foi_concluido, resumo as resumo_checkpoint
from services.fluxos.flow_desmembramento_pw import _chave_checkpoint
from state.flow_runner import FlowRunnerState

DESCRICAO_PADRAO = "Solicito atualização de sistema..."

# Modos com memória por lote (services/dados/memoria_lote.py), 16/11.
_MODOS_LOTE = ("itom", "doc", "itemb")
# Campos da tela que cada modo precisa para rodar de novo ("Meus fluxos" →
# Retomar). "kb" é o kb_selecionado.
_CAMPOS_DO_MODO = {
    "completo": ("chamado_pai", "descricao", "csv_texto", "kb"),
    "criar":    ("chamado_pai", "descricao", "csv_texto"),
    "bc":       ("filhos_texto", "kb"),
    "itom":     ("itom_texto",),
    "itemb":    ("itemb_texto",),
    "acoes":    ("chamado_pai", "csv_texto", "tipo_acoes"),
    "doc":      ("doc_chamados", "doc_nome", "doc_caminho"),
}
# O que conta como feito (não refaz no Retomar). Erro fica pendente.
_FEITO_ANEXO = ("anexado", "já anexado")
_FEITO_ITEMB = ("corrigido", "já estava certo", "não corrigido")


def _com_memoria(log, k, itens, refs, fluxo, matricula, do_zero, rodar, feito) -> None:
    """Pula o que o lote já fez, roda o resto e anota cada chamado que deu
    certo NA HORA (o fluxo avisa por `ao_terminar`, 16/11).
    `rodar(indices, ao_terminar)` roda só esses; o fluxo chama
    ao_terminar(posição na lista recebida, situação)."""
    from services.dados import memoria_lote
    feitos = memoria_lote.abrir(k, itens, refs, fluxo=fluxo, origem="ui",
                                matricula=matricula, do_zero=do_zero)
    faltam = [i for i in range(len(itens)) if i not in feitos]
    if feitos:
        log(f"Retomando: {len(feitos)} de {len(itens)} já feitos antes; pulei.", "info")
    if not faltam:
        log("Nada a fazer: o lote inteiro já foi feito.", "success")
        return

    def ao_terminar(j: int, situacao: str) -> None:
        if situacao in feito:
            memoria_lote.marcar(k, faltam[j], situacao=situacao)

    rodar(faltam, ao_terminar)


@dataclasses.dataclass
class AcaoTela:
    nome: str
    base: str
    descricao: str


def _coluna_tombo(colunas: list[str]) -> str:
    """Nome da coluna do tombo nos Dados de Iteração ("" = não tem)."""
    return next((c for c in colunas if c.strip().lower() == "tombo"), "")


def _parse_csv(texto: str):
    """Devolve (colunas, linhas) a partir do CSV colado (1a linha = cabecalho)."""
    rows = list(csv.reader(io.StringIO(texto.strip())))
    if not rows:
        return [], []
    colunas = [c.strip() for c in rows[0]]
    linhas = [
        [v.strip() for v in row]
        for row in rows[1:]
        if any(v.strip() for v in row)
    ]
    return colunas, linhas


class DesmembramentoState(FlowRunnerState, rx.State):  # mixin + rx.State: logs/rodando proprios
    modo: str = "completo"
    chamado_pai: str = ""
    descricao: str = DESCRICAO_PADRAO
    csv_texto: str = ""
    filhos_texto: str = ""
    kb_selecionado: str = ""
    kbs: list[str] = []
    itom_texto: str = ""      # 'Chamado,tombo' por linha
    doc_chamados: str = ""    # Importar documento: chamados, um por linha
    doc_nome: str = ""        # nome do PDF recebido
    doc_caminho: str = ""     # onde ele foi gravado
    itemb_texto: str = ""     # Corrigir Item B: 'Chamado,tombo' por linha

    # Por ação (16/12): modelos de services/dados/desmembramento_acoes.py.
    tipos_acoes: list[str] = []
    tipo_acoes: str = ""
    acoes: list[AcaoTela] = []        # as do tipo escolhido, como estão salvas
    rascunho: list[AcaoTela] = []     # edição em andamento
    editando_acoes: bool = False
    acoes_editadas: bool = False      # esta máquina mudou o padrão do tipo

    # Diálogo de checkpoint
    cp_aberto: bool = False
    cp_modo: str = ""      # "pendente" | "concluido"
    cp_resumo: str = ""
    cp_label: str = ""

    @rx.event
    def on_load(self):
        from services.dados import kb_store
        entries = kb_store.carregar()
        self.kbs = [e["nome_artigo"] for e in entries]
        self._carregar_acoes()

    # ------------------------------------------------------------- por ação
    def _carregar_acoes(self):
        from services.dados import desmembramento_acoes as da
        tipos = da.ler()
        self.tipos_acoes = list(tipos)
        if self.tipo_acoes not in tipos:
            self.tipo_acoes = self.tipos_acoes[0] if self.tipos_acoes else ""
        self.acoes = [AcaoTela(a.nome, a.base, a.descricao)
                      for a in tipos.get(self.tipo_acoes, [])]
        self.acoes_editadas = da.editado(self.tipo_acoes)

    @rx.event
    def set_tipo_acoes(self, v: str):
        if self.editando_acoes:
            return rx.toast.error("Salve ou cancele a edição antes de trocar o tipo.")
        self.tipo_acoes = v
        self._carregar_acoes()

    @rx.event
    def editar_acoes(self):
        self.rascunho = [AcaoTela(a.nome, a.base, a.descricao) for a in self.acoes]
        self.editando_acoes = True

    @rx.event
    def cancelar_acoes(self):
        self.editando_acoes = False
        self.rascunho = []

    @rx.event
    def set_acao(self, i: int, campo: str, valor: str):
        r = list(self.rascunho)
        if 0 <= i < len(r) and campo in ("nome", "base", "descricao"):
            r[i] = dataclasses.replace(r[i], **{campo: valor})
            self.rascunho = r

    @rx.event
    def adicionar_acao(self):
        self.rascunho = self.rascunho + [AcaoTela("", "", "")]

    @rx.event
    def remover_acao(self, i: int):
        self.rascunho = [a for j, a in enumerate(self.rascunho) if j != i]

    @rx.event
    def restaurar_acoes(self):
        from services.dados import desmembramento_acoes as da
        da.restaurar(self.tipo_acoes)
        self.editando_acoes = False
        self.rascunho = []
        self._carregar_acoes()
        return rx.toast.success("Ações de volta ao padrão.")

    @rx.event
    def salvar_acoes(self):
        from services.dados import desmembramento_acoes as da
        erros = []
        for n, a in enumerate(self.rascunho, 1):
            if not a.nome.strip():
                erros.append(f"Ação {n}: falta o nome.")
            if not a.base:
                erros.append(f"Ação {n}: escolha a Base.")
            if not a.descricao.strip():
                erros.append(f"Ação {n}: falta a descrição.")
        if not self.rascunho:
            erros.append("Deixe ao menos uma ação.")
        if erros:
            return rx.toast.error(" ".join(erros))
        try:
            da.gravar(self.tipo_acoes, [da.Acao(a.nome.strip(), a.base, a.descricao.strip())
                                        for a in self.rascunho])
        except Exception as e:
            return rx.toast.error(f"Não consegui salvar: {e}")
        self.editando_acoes = False
        self.rascunho = []
        self._carregar_acoes()
        return rx.toast.success("Ações salvas.")

    # setters
    @rx.event
    def set_modo(self, v: str | list[str]):
        # O segmented_control declara on_change como str | list[str] (suporta
        # multi-seleção); aqui é single, então normalizamos para str.
        self.modo = v if isinstance(v, str) else (v[0] if v else "completo")

    @rx.event
    def set_chamado_pai(self, v: str):
        self.chamado_pai = v

    @rx.event
    def set_descricao(self, v: str):
        self.descricao = v

    @rx.event
    def set_csv_texto(self, v: str):
        self.csv_texto = v

    @rx.event
    def set_filhos_texto(self, v: str):
        self.filhos_texto = v

    @rx.event
    def set_kb(self, v: str):
        self.kb_selecionado = v

    @rx.event
    def set_itom_texto(self, v: str):
        self.itom_texto = v

    @rx.event
    def set_itemb_texto(self, v: str):
        self.itemb_texto = v

    @rx.event
    def set_doc_chamados(self, v: str):
        self.doc_chamados = v

    @rx.event
    async def receber_doc(self, files: list[rx.UploadFile]):
        """Grava o PDF enviado em %LOCALAPPDATA%\\Automatic\\documentos_importados
        (fora do projeto: não dispara o hot-reload), com o nome original."""
        import os
        import re
        from services.paths import APP_LOCAL_DIR
        if not files:
            return
        f = files[0]
        nome = re.sub(r'[\\/:*?"<>|]', "_", os.path.basename(f.name or "documento.pdf"))
        if not nome.lower().endswith(".pdf"):
            self.logs = self.logs + [self._linha("Envie um arquivo PDF.", "error")]
            return
        pasta = APP_LOCAL_DIR / "documentos_importados"
        pasta.mkdir(parents=True, exist_ok=True)
        destino = pasta / nome
        destino.write_bytes(await f.read())
        self.doc_nome, self.doc_caminho = nome, str(destino)

    # ---------------------------------------------------------------- helpers
    def _filhos(self) -> list[str]:
        return [l.strip() for l in self.filhos_texto.splitlines() if l.strip()]

    def _validar(self) -> list[str]:
        erros = []
        if self.modo == "acoes":
            if not self.chamado_pai.strip():
                erros.append("Preencha o número do chamado de Referência.")
            colunas, linhas = _parse_csv(self.csv_texto)
            if not linhas:
                erros.append("Cole os Dados de Iteração (cabeçalho + ao menos uma linha).")
            elif not _coluna_tombo(colunas):
                erros.append("Os Dados de Iteração precisam de uma coluna 'Tombo' (vai para o Item B).")
            else:
                k = colunas.index(_coluna_tombo(colunas))
                if any(len(l) <= k or not l[k].strip() for l in linhas):
                    erros.append("Há linha sem tombo nos Dados de Iteração.")
            if self.editando_acoes:
                erros.append("Salve ou cancele a edição das ações antes de iniciar.")
            if not self.acoes:
                erros.append("O tipo escolhido não tem ações.")
            for a in self.acoes:
                if a.base not in self.kbs:
                    erros.append(f"A Base de '{a.nome}' não está nas Bases de Conhecimento: {a.base}")
        if self.modo in ("completo", "criar"):
            if not self.chamado_pai.strip():
                erros.append("Preencha o número do chamado de Referência.")
            if not _parse_csv(self.csv_texto)[1]:
                erros.append("Cole o CSV (cabeçalho + ao menos uma linha).")
        if self.modo in ("completo", "bc"):
            if not self.kb_selecionado:
                erros.append("Selecione uma Base de Conhecimento.")
        if self.modo == "bc" and not self._filhos():
            erros.append("Cole a lista de chamados filhos.")
        if self.modo in ("itom", "itemb"):
            from services.fluxos.flow_anexo_itom_pw import ler_pares
            texto = self.itom_texto if self.modo == "itom" else self.itemb_texto
            linhas, problemas = ler_pares(texto)
            erros += problemas
            if not linhas and not problemas:
                erros.append("Cole as linhas 'Chamado,tombo'.")
        if self.modo == "doc":
            from services.fluxos.flow_anexo_itom_pw import ler_chamados
            chamados, problemas = ler_chamados(self.doc_chamados)
            erros += problemas
            if not chamados and not problemas:
                erros.append("Cole os chamados (um por linha).")
            if not self.doc_caminho:
                erros.append("Escolha o documento (PDF).")
        return erros

    def _lote(self) -> tuple[str, list[str], list[str]]:
        """Itom, Importar documento e Corrigir Item B: (chave, itens, chamados)."""
        from services.dados.memoria_lote import chave
        from services.fluxos.flow_anexo_itom_pw import ler_chamados, ler_pares
        if self.modo == "doc":
            refs, _ = ler_chamados(self.doc_chamados)
            itens = [f"{c},{self.doc_nome}" for c in refs]
        else:
            texto = self.itom_texto if self.modo == "itom" else self.itemb_texto
            linhas, _ = ler_pares(texto)
            refs = [l.chamado for l in linhas]
            itens = [f"{l.chamado},{l.tombo}" for l in linhas]
        return chave(self.modo, itens), itens, refs

    def _chave(self) -> str:
        if self.modo == "bc":
            return _chave_checkpoint(self._filhos())
        if self.modo in _MODOS_LOTE:
            return self._lote()[0]
        return self.chamado_pai.strip()

    def _label(self) -> str:
        if self.modo in _MODOS_LOTE:
            refs = self._lote()[2]
            return (refs[0] + (f" (+{len(refs) - 1})" if len(refs) > 1 else "")) if refs else ""
        if self.modo == "bc":
            filhos = self._filhos()
            return filhos[0] if filhos else ""
        return self.chamado_pai.strip()

    def _parametros(self) -> dict:
        """O que a tela tem deste lote, para o Retomar do "Meus fluxos"."""
        p = {"modo": self.modo}
        for campo in _CAMPOS_DO_MODO.get(self.modo, ()):
            p[campo] = self.kb_selecionado if campo == "kb" else getattr(self, campo)
        if self.modo == "acoes":
            # As ações DESTA rodada: o Retomar precisa da mesma lista (o
            # checkpoint conta linha = tombo × ação), mesmo que editem depois.
            p["acoes"] = [dataclasses.asdict(a) for a in self.acoes]
        return p

    @rx.event
    def carregar_lote(self, p: dict):
        """"Meus fluxos" → Retomar: põe o lote de volta na tela e abre o
        diálogo de checkpoint (Retomar / Começar do zero), como se o técnico
        tivesse colado tudo de novo e clicado em Iniciar."""
        import os
        if self.rodando:
            self.logs = self.logs + [self._linha(
                "Já tem um fluxo rodando nesta tela; espere terminar para retomar outro.", "error")]
            return
        modo = p.get("modo", "")
        if modo not in _CAMPOS_DO_MODO:
            return
        self.modo = modo
        for campo in _CAMPOS_DO_MODO[modo]:
            if campo == "kb":
                self.kb_selecionado = p.get("kb", "")
            elif campo == "tipo_acoes":
                self.tipo_acoes = p.get("tipo_acoes", "")
                self._carregar_acoes()
                if p.get("acoes"):
                    self.acoes = [AcaoTela(**a) for a in p["acoes"]]
                    self.editando_acoes = False
            else:
                setattr(self, campo, p.get(campo, ""))
        self.logs = [self._linha("Lote carregado do \"Meus fluxos\".", "info")]
        if modo == "doc" and not os.path.exists(self.doc_caminho):
            self.logs = self.logs + [self._linha(
                f"O documento {self.doc_nome} não está mais na pasta; envie-o de novo.", "error")]
            self.doc_caminho = ""
            return
        return DesmembramentoState.iniciar

    # ---------------------------------------------------------------- iniciar
    @rx.event
    def iniciar(self):
        erros = self._validar()
        if erros:
            self.logs = self.logs + [self._linha(e, "error") for e in erros]
            return

        chave = self._chave()
        if foi_concluido(chave):
            self.cp_modo = "concluido"
            self.cp_label = self._label()
            self.cp_aberto = True
            return
        if existe_pendente(chave):
            self.cp_modo = "pendente"
            self.cp_label = self._label()
            self.cp_resumo = resumo_checkpoint(chave)
            self.cp_aberto = True
            return
        return DesmembramentoState.executar(False)

    # botões do diálogo
    @rx.event
    def cp_cancelar(self):
        self.cp_aberto = False

    @rx.event
    def cp_retomar(self):
        self.cp_aberto = False
        return DesmembramentoState.executar(False)

    @rx.event
    def cp_do_zero(self):
        self.cp_aberto = False
        return DesmembramentoState.executar(True)

    # ---------------------------------------------------------------- executar
    @rx.event(background=True)
    async def executar(self, iniciar_do_zero: bool):
        async with self:
            if self.rodando:
                return
            modo = self.modo
            chamado = self.chamado_pai.strip()
            descricao = self.descricao
            csv_texto = self.csv_texto
            filhos = self._filhos()
            kb_nome = self.kb_selecionado
            itom_texto = self.itom_texto
            doc_chamados = self.doc_chamados
            doc_caminho = self.doc_caminho
            itemb_texto = self.itemb_texto
            acoes = [(a.nome, a.base, a.descricao) for a in self.acoes]
            lote = self._lote() if modo in _MODOS_LOTE else None
            chave_lote, parametros_lote = self._chave(), self._parametros()
            self.logs = []
            self.rodando = True

        from services.dados import credenciais
        matricula, senha = credenciais.carregar()
        if not matricula or not senha:
            async with self:
                self.logs = self.logs + [self._linha(
                    "Credenciais nao cadastradas (configure no app).", "error")]
                self.rodando = False
            return

        # Para o "Retomar" do "Meus fluxos" (16/11). Falhar aqui não impede o fluxo.
        try:
            from services.dados import memoria_lote
            memoria_lote.guardar_parametros(chave_lote, parametros_lote)
        except Exception:
            pass

        if modo == "itom":
            from services.fluxos import flow_anexo_itom_pw as anexo
            linhas, _ = anexo.ler_pares(itom_texto)

            def worker_itom(log, emit):
                def rodar(indices, ao_terminar):
                    anexo.executar([linhas[i] for i in indices], matricula, senha, log,
                                   ao_terminar=ao_terminar)
                _com_memoria(log, *lote, "desmembramento_itom", matricula,
                             iniciar_do_zero, rodar, _FEITO_ANEXO)

            async for _ in self._rodar_sync(worker_itom):
                yield
            async with self:
                self.rodando = False
            yield
            return

        if modo == "itemb":
            from services.fluxos.flow_anexo_itom_pw import ler_pares
            from services.fluxos.flow_corrigir_chamado_pw import corrigir_itens_b
            linhas, _ = ler_pares(itemb_texto)
            pares = [(l.chamado, l.tombo) for l in linhas]

            def worker_itemb(log, emit):
                def rodar(indices, ao_terminar):
                    corrigir_itens_b([pares[i] for i in indices], matricula, senha, log,
                                     ao_terminar=ao_terminar)
                _com_memoria(log, *lote, "desmembramento_itemb", matricula,
                             iniciar_do_zero, rodar, _FEITO_ITEMB)

            async for _ in self._rodar_sync(worker_itemb):
                yield
            async with self:
                self.rodando = False
            yield
            return

        if modo == "doc":
            from services.fluxos import flow_anexo_itom_pw as anexo
            chamados, _ = anexo.ler_chamados(doc_chamados)

            def worker_doc(log, emit):
                def rodar(indices, ao_terminar):
                    anexo.anexar_documento([chamados[i] for i in indices], doc_caminho,
                                           matricula, senha, log, ao_terminar=ao_terminar)
                _com_memoria(log, *lote, "desmembramento_doc", matricula,
                             iniciar_do_zero, rodar, _FEITO_ANEXO)

            async for _ in self._rodar_sync(worker_doc):
                yield
            async with self:
                self.rodando = False
            yield
            return

        if modo == "acoes":
            import pandas as pd
            from services.dados import kb_store
            bases = {e["nome_artigo"]: e for e in kb_store.carregar()}
            colunas, linhas = _parse_csv(csv_texto)
            df = pd.DataFrame(linhas, columns=colunas)
            col_tombo = _coluna_tombo(colunas)

            def worker_acoes(log, emit):
                from services.assyst.browser_pw import NavegadorPW
                from services.fluxos.kb_manager_pw import executar_kb_unica_pw
                from services.fluxos.flow_desmembramento_acoes_pw import FluxoPorAcaoPW

                def kb_da(nome_base):
                    e = bases[nome_base]
                    cfg = {"keyword": e["keyword"], "nome_artigo": e["nome_artigo"]}
                    return lambda p, l: executar_kb_unica_pw(p, l, cfg, voltar_ao_evento=True)

                lista = [(nome, descricao, kb_da(base)) for nome, base, descricao in acoes]
                with NavegadorPW(log) as page:
                    FluxoPorAcaoPW(page, matricula, senha, log).executar(
                        df=df, coluna_tombo=col_tombo, acoes=lista,
                        numero_chamado=chamado, iniciar_do_zero=iniciar_do_zero,
                    )

            async for _ in self._rodar_sync(worker_acoes):
                yield
            async with self:
                self.rodando = False
            yield
            return

        # Monta o kb_config a partir do nome selecionado (lê o kb_store fresco).
        kb_config = None
        if modo in ("completo", "bc"):
            from services.dados import kb_store
            entry = next((e for e in kb_store.carregar() if e["nome_artigo"] == kb_nome), None)
            if not entry:
                async with self:
                    self.logs = self.logs + [self._linha("Base de Conhecimento não encontrada.", "error")]
                    self.rodando = False
                return
            kb_config = {"keyword": entry["keyword"], "nome_artigo": entry["nome_artigo"]}

        # DataFrame para os modos que iteram CSV.
        df = None
        if modo in ("completo", "criar"):
            import pandas as pd
            colunas, linhas = _parse_csv(csv_texto)
            df = pd.DataFrame(linhas, columns=colunas)

        def worker(log, emit):
            from services.assyst.browser_pw import NavegadorPW
            from services.fluxos.kb_manager_pw import executar_kb_unica_pw
            from services.fluxos.flow_desmembramento_pw import (
                FluxoCompletoPW, FluxoCriarPW, FluxoBCPW,
            )
            # Só Base navega para o próximo chamado logo depois da BC, então não
            # precisa voltar à tela do evento — e era ali que ele travava. Criar+Base
            # precisa: a duplicação da linha seguinte parte do evento aberto.
            voltar = modo != "bc"
            kb_function = (
                lambda p, l: executar_kb_unica_pw(p, l, kb_config, voltar_ao_evento=voltar)
            ) if kb_config else None

            with NavegadorPW(log) as page:
                if modo == "completo":
                    FluxoCompletoPW(page, matricula, senha, log).executar(
                        df=df, descricao_base=descricao, numero_chamado=chamado,
                        kb_function=kb_function, iniciar_do_zero=iniciar_do_zero,
                    )
                elif modo == "criar":
                    FluxoCriarPW(page, matricula, senha, log).executar(
                        df=df, descricao_base=descricao, numero_chamado=chamado,
                        iniciar_do_zero=iniciar_do_zero,
                    )
                else:  # bc
                    FluxoBCPW(page, matricula, senha, log).executar(
                        filhos=filhos, kb_function=kb_function,
                        iniciar_do_zero=iniciar_do_zero,
                    )

        async for _ in self._rodar_sync(worker):
            yield

        async with self:
            self.rodando = False
        yield
