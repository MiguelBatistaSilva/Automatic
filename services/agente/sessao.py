"""
services/agente/sessao.py — Uma sessão do Assyst para um PLANO inteiro.

Antes cada ferramenta abria o próprio Chrome (via bot/services/*) e fazia
login. Num plano de vários passos isso seria um login e uma licença por
passo. Aqui o navegador abre na primeira vez que um passo pede a página e
é fechado no fim do plano — todos os passos usam a mesma sessão.

Os fluxos (services/fluxos/flow_*_pw.py) já recebem a página pronta, então nenhum
arquivo de fluxo mudou para isto (2026-10-01).

ATENÇÃO: o Playwright sync se prende à thread que o criou. Criar, usar e
fechar a Sessao na MESMA thread (a do executor do plano).
"""

import dataclasses

from services.assyst.browser_pw import NavegadorPW, _fazer_login_pw, _tela_de_login_pw

# 01/12: recuperação de sessão no padrão da aba Requisição. UM relogin por
# execução: em 27/11 o "loop" foi outro técnico entrando com a MESMA matrícula —
# relogar de novo derrubaria ele, e os dois ficariam se derrubando.
MAX_RELOGINS = 1
CAIU_DE_NOVO = ("A sessão do Assyst caiu de novo — alguém entrou com a sua matrícula? "
                "Parei aqui; o que faltou fica pendente.")
# 02/12: gravação em que a sessão caiu NÃO é refeita (pode ter sido salva antes).
CONFERIR = "a sessão caiu — confira no Assyst antes de tentar de novo"
NAO_TENTADO = "não tentado (sessão caiu)"


class ErroSessao(Exception):
    """Não deu para abrir/logar — a mensagem vai para o técnico."""


@dataclasses.dataclass
class Resultado:
    texto: str        # markdown que aparece na conversa
    ok: bool = True   # False interrompe o plano (os passos seguintes não rodam)
    # Arquivos gerados no computador do técnico (ex.: o termo em PDF/ODT):
    # viram botões "Abrir" na conversa (10/10).
    arquivos: list[str] = dataclasses.field(default_factory=list)


class Sessao:
    def __init__(self, matricula: str, senha: str, log,
                 modo_teste: bool = False, iniciar_do_zero: bool = False, chat_id=None):
        self.matricula = matricula
        self.senha = senha
        self.log = log
        self.modo_teste = modo_teste
        self.iniciar_do_zero = iniciar_do_zero
        self.chat_id = chat_id   # Telegram: de quem é o início agendado
        self._nav = None
        self._page = None
        self.relogins = 0
        self.parou = False   # caiu de novo: o resto da execução não é tentado

    def pagina(self):
        """A página logada. Abre o navegador e loga só na primeira chamada."""
        if self._page is None:
            self._nav = NavegadorPW(self.log)
            self._page = self._nav.__enter__()
            if not _fazer_login_pw(self._page, self.matricula, self.senha, self.log):
                raise ErroSessao("Falha no login do Assyst.")
        return self._page

    def caiu(self) -> bool:
        """A sessão caiu? Banner de logout OU tela de login sem ele. Olhar só
        DEPOIS de uma falha (com a sessão viva não há tela de login). Nunca levanta."""
        return self._page is not None and _tela_de_login_pw(self._page)

    def relogar(self) -> bool:
        """Loga de novo na MESMA página. False = já relogou nesta execução (ver
        MAX_RELOGINS) ou o login falhou: quem chama para e avisa CAIU_DE_NOVO."""
        if self._page is None or self.relogins >= MAX_RELOGINS:
            self.parou = True
            return False
        self.relogins += 1
        self.log("Sessão do Assyst caiu — fazendo login de novo...", "error")
        try:
            ok = bool(_fazer_login_pw(self._page, self.matricula, self.senha, self.log))
        except Exception:
            ok = False
        self.parou = not ok
        return ok

    def recuperar(self) -> "bool | None":
        """Chamar depois de UMA falha num item. None = não foi queda de sessão
        (falha comum, segue como antes); True = caiu e relogou; False = caiu e
        não deu para relogar (`parou` fica True: pare e marque NAO_TENTADO)."""
        if self.parou:
            return False
        if not self.caiu():
            return None
        if self.relogar():
            return True
        self.log(CAIU_DE_NOVO, "error")
        return False

    def ler(self, fn):
        """Leitura com recuperação (02/12): `fn()` devolve None na falha. Se a
        sessão caiu, reloga e lê de novo UMA vez — ler duas vezes não estraga nada."""
        if self.parou:
            return None

        def tentar():
            try:
                return fn(), None
            except Exception as e:
                return None, e
        v, erro = tentar()
        if v is None and self.recuperar():
            v, erro = tentar()
        if v is None and erro is not None:
            raise erro
        return v

    def fechar(self):
        if self._nav is not None:
            try:
                self._nav.__exit__(None, None, None)
            finally:
                self._nav = self._page = None


def executar_plano(acoes, sessao: Sessao, executar, emitir) -> None:
    """Roda os passos EM FILA na mesma sessão e fecha o navegador no fim.

    `executar(acao, sessao) -> Resultado` roda um passo; `emitir(tipo, dado)`
    avisa quem acompanha: ("passo", (i, "rodando"|"pulado")), ("resultado",
    (i, Resultado)) e ("fim", None) — este SEMPRE, mesmo com exceção.
    Passo que falha (ok=False) interrompe o plano: os seguintes viram "pulado"
    — no fluxo de investigação, o passo seguinte depende do anterior.
    """
    try:
        for i, acao in enumerate(acoes):
            emitir("passo", (i, "rodando"))
            try:
                r = executar(acao, sessao)
            except Exception as e:
                r = Resultado(f"Erro inesperado em '{acao.titulo}': {e}", ok=False)
            if getattr(acao, "escreve", False):
                # A ação mudou (ou pode ter mudado) o chamado: a ficha
                # guardada ficou velha (services/agente/ficha.py, 23/10).
                from services.agente import ficha
                ficha.esquecer(*ficha.numeros_da_acao(acao.args))
            emitir("resultado", (i, r))
            if not r.ok:
                for j in range(i + 1, len(acoes)):
                    emitir("passo", (j, "pulado"))
                break
    finally:
        try:
            sessao.fechar()
        finally:
            emitir("fim", None)
