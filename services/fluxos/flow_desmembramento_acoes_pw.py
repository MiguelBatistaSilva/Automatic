"""
services/fluxos/flow_desmembramento_acoes_pw.py — Desmembramento "Por ação"
(16/12).

Irmão do Criar + Base (FluxoCompletoPW), com duas diferenças:
  1. Cada TOMBO dos Dados de Iteração gera UM filho POR AÇÃO do modelo (ex.:
     "Baixa de Imagem" → Nomenclatura, PJeOffice, Itom, Kaspersky), cada filho
     com a descrição e a Base de Conhecimento daquela ação. Linha do
     checkpoint = tombo × ação, na ordem: todas as ações do 1º tombo, depois
     as do 2º...
  2. O Item B vira o tombo ('*tombo') NA TELA DA DUPLICAÇÃO, antes do Salvar
     (um salvamento só por filho). Mesmo caminho da Requisição: limpa o
     Produto B (senão o *tombo não é achado) e, se o tombo não for achado no
     Assyst, o campo fica IC NÃO LOCALIZADO e o log avisa.

Arquivo novo de propósito: os modos que já funcionam (flow_desmembramento_pw)
não foram tocados; daqui só se REUSA a base (login, Continuar, BC, relogin) e
os helpers de tela.
"""

from services.assyst.assyst_common import (
    _abrir_txt_filhos, _montar_descricao, _registrar_filho,
)
from services.assyst.browser_pw import (
    _capturar_numero_filho_pw, _fazer_login_pw, _navegar_para_chamado_pw,
    _numero_do_titulo, _preencher_descricao_pw, _relogin_pw, _sessao_expirada_pw,
)
from services.dados.checkpoint import (
    STATUS_CONCLUIDO, STATUS_PENDENTE, STATUS_SALVO, esta_corrompido,
    existe_pendente, foi_concluido, inicializar, marcar_concluido_linha,
    marcar_salvo, numero_filho, status_linha,
)
from services.fluxos.flow_desmembramento_pw import (
    _MSG_CHECKPOINT_ILEGIVEL, _SEL_DUPLICAR, _SEL_SALVAR, FluxoDesmembramentoPW,
)


class FluxoPorAcaoPW(FluxoDesmembramentoPW):
    """`acoes`: [(nome, descricao_modelo, kb_function)]."""

    FLUXO = "desmembramento_acoes"

    # ------------------------------------------------------------------ Item B
    def _preencher_item_b(self, tombo: str) -> bool:
        from services.fluxos.flow_corrigir_chamado_pw import (
            _limpar_produto_b, _prefixo, item_b_ja_certo,
        )
        from services.fluxos.flow_requisicao_pw import _preencher_item_b, _valor_de
        from services.regras.requisicao_campos import POR_CHAVE

        prefixo = _prefixo(self.page)
        if not prefixo:
            self.log("A tela do chamado novo não mostrou os campos (Item B).", "error")
            return False
        campo = POR_CHAVE["item_b"]
        alvo = f"*{tombo}"
        atual = _valor_de(self.page, prefixo, campo)
        if item_b_ja_certo(atual, alvo):
            self.log(f"Item B já é o do tombo ({atual}).", "info")
            return True
        try:
            _limpar_produto_b(self.page, self.log, prefixo)
            varios: list[str] = []
            if not _preencher_item_b(self.page, self.log, prefixo, campo, alvo, varios):
                self.log(f"O Item B não aceitou {alvo}.", "error")
                return False
        except Exception as e:
            self.log(f"Erro ao preencher o Item B: {e}", "error")
            return False
        depois = _valor_de(self.page, prefixo, campo)
        if varios:
            self.log(f"Tombo {tombo} tem {len(varios)} itens no Assyst "
                     f"({', '.join(varios)}); ficou {depois}. Confira depois.", "error")
        elif tombo not in (depois or ""):
            self.log(f"Tombo {tombo} não achado no Assyst; Item B ficou {depois}.", "error")
        else:
            self.log(f"Item B: {depois}", "success")
        return True

    # ------------------------------------------------------------ criar filho
    def _criar_filho(self, numero_chamado: str, descricao: str, tombo: str) -> str | None:
        """Duplicar -> Continuar -> Item B -> Descrição -> Salvar -> número.
        None = não salvou (a linha fica pendente e é retentada). Exceções
        largas de propósito: ver a nota em FluxoDesmembramentoPW._criar_chamado_filho."""
        try:
            self.page.click(_SEL_DUPLICAR, timeout=20000)
            self.log("Clicado em 'Salvar como novo'.", "success")
        except Exception as e:
            if not _sessao_expirada_pw(self.page):
                self.log(f"Erro ao duplicar: {e}", "error")
                return None
            if not _relogin_pw(self.page, numero_chamado, self.usuario, self.senha, self.log):
                return None
            try:
                self.page.click(_SEL_DUPLICAR, timeout=20000)
            except Exception as e2:
                self.log(f"Erro ao duplicar: {e2}", "error")
                return None

        if not self._clicar_continuar():
            return None
        if tombo and not self._preencher_item_b(tombo):
            return None
        if not _preencher_descricao_pw(self.page, self.log, descricao):
            return None

        titulo_antes = _numero_do_titulo(self.page)
        try:
            self.page.click(_SEL_SALVAR, timeout=20000)
            self.log("Chamado salvo.", "success")
        except Exception as e:
            self.log(f"Erro ao salvar: {e}", "error")
            return None
        return _capturar_numero_filho_pw(self.page, self.log, titulo_antes)

    # ---------------------------------------------------------------- executar
    def executar(self, df, coluna_tombo: str, acoes: list, numero_chamado: str,
                 iniciar_do_zero: bool = False) -> None:
        numero_chamado = numero_chamado.strip()
        linhas = [(row, acao) for _, row in df.iterrows() for acao in acoes]
        total = len(linhas)
        filhos_novos = []

        if esta_corrompido(numero_chamado):
            self.log(_MSG_CHECKPOINT_ILEGIVEL.format(chave=numero_chamado), "error")
            return
        if iniciar_do_zero or (not existe_pendente(numero_chamado) and not foi_concluido(numero_chamado)):
            self.log("Inicializando checkpoint...", "info")
            inicializar(numero_chamado, total, fluxo=self.FLUXO, origem=self.origem,
                        matricula=self.usuario)
        else:
            feitos = sum(status_linha(numero_chamado, i) == STATUS_CONCLUIDO for i in range(total))
            salvos = sum(status_linha(numero_chamado, i) == STATUS_SALVO for i in range(total))
            self.log(f"Retomando: {feitos} concluídas, {salvos} salvas sem BC, "
                     f"{total - feitos - salvos} pendentes.", "status")

        if not _fazer_login_pw(self.page, self.usuario, self.senha, self.log):
            return
        if not _navegar_para_chamado_pw(self.page, numero_chamado, self.log):
            return

        self.log(f"--- INICIANDO: {len(df)} tombo(s) × {len(acoes)} ação(ões) = "
                 f"{total} chamados ---", "status")
        for index, (row, (nome, modelo, kb_function)) in enumerate(linhas):
            tombo = str(row[coluna_tombo]).strip()
            rotulo = f"{index + 1}/{total} · tombo {tombo} · {nome}"
            st = status_linha(numero_chamado, index)
            if st == STATUS_CONCLUIDO:
                self.log(f"{rotulo}: já concluída, pulando.", "info")
                continue
            self.log(f"--- {rotulo} | status: {st} ---", "status")
            if not self._relogar_se_preciso(numero_chamado):
                return

            # FASE 1 — criar o filho (Item B + descrição da ação)
            if st == STATUS_PENDENTE:
                num_filho = self._criar_filho(numero_chamado, _montar_descricao(modelo, row), tombo)
                if not num_filho:
                    # Sem número = o Assyst não salvou (campo inválido, 18/12):
                    # fica PENDENTE, nada de Base numa tela não salva.
                    self.log(f"{rotulo}: não criado (sem número do filho); fica "
                             "pendente para a próxima execução.", "error")
                    _navegar_para_chamado_pw(self.page, numero_chamado, self.log)
                    continue
                _registrar_filho(numero_chamado, num_filho)
                filhos_novos.append(num_filho)
                marcar_salvo(numero_chamado, index, numero_filho=num_filho)
                self.log(f"Checkpoint: {rotulo} SALVA. Filho: {num_filho}", "info")
            else:
                num_filho = numero_filho(numero_chamado, index)
                if not num_filho:
                    self.log(f"{rotulo}: salva mas sem número do filho. Pulando.", "error")
                    continue
                self.log(f"{rotulo}: já salva. Abrindo o filho {num_filho}...", "status")
                if not _navegar_para_chamado_pw(self.page, num_filho, self.log):
                    self.log(f"Não foi possível abrir o filho {num_filho}.", "error")
                    continue

            # FASE 2 — Base de Conhecimento da ação
            if not self._relogar_se_preciso(numero_chamado):
                return
            self.log(f"Adicionando a Base de '{nome}'...", "status")
            bc_ok = self._adicionar_bc(kb_function)
            if bc_ok:
                marcar_concluido_linha(numero_chamado, index)
                self.log(f"Checkpoint: {rotulo} CONCLUÍDA.", "success")
            else:
                self.log(f"{rotulo}: Base não adicionada; será retentada.", "error")
            # A próxima duplicação parte do evento aberto (como no Criar + Base).
            if self.navegacao_perdida or not bc_ok:
                _navegar_para_chamado_pw(self.page, num_filho or numero_chamado, self.log)
            if not self._relogar_se_preciso(numero_chamado):
                return

        feitos = sum(status_linha(numero_chamado, i) == STATUS_CONCLUIDO for i in range(total))
        salvos = sum(status_linha(numero_chamado, i) == STATUS_SALVO for i in range(total))
        if feitos == total:
            self.log(f"Todos os {total} chamados processados com sucesso!", "success")
        else:
            self.log(f"Fim: {feitos}/{total} concluídas"
                     + (f", {salvos} salvas sem Base" if salvos else "")
                     + ". Execute de novo para completar.", "status")
        if filhos_novos:
            self.log(f"Abrindo arquivo de chamados filhos ({len(filhos_novos)} novos)...", "info")
            _abrir_txt_filhos(numero_chamado)
