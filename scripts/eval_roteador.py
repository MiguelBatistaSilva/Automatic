"""
eval_roteador.py — Prova com gabarito do ROTEADOR do Assistente (08/10).

Confere, para pedidos de exemplo, se services/agente/roteador.py escolhe o
domínio certo. NÃO chama a IA nem o Assyst: roda em menos de 1 s e não gasta
tokens. Rodar a cada mudança no roteador, em domínio novo (ex.: documentos)
ou quando um pedido real cair no domínio errado — esse pedido vira um caso.

Uso:
    python scripts/eval_roteador.py          (sai com código 1 se algum caso falhar)

Critério de cada caso:
  - esperado = conjunto de domínios: TODOS precisam ter sido escolhidos.
    Domínio A MAIS é só AVISO: gasta um pouco mais de tokens, mas a IA
    continua com a ferramenta certa.
  - esperado = None ("não sei"): o roteador TEM que mandar tudo. Escolher um
    domínio aqui é erro — a IA ficaria sem as outras ferramentas.
  - esperado = NAO_FILAS: qualquer coisa, menos o domínio de filas (pedidos
    que falam de fila mas não são para configurar).
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services.agente.roteador import dominios

NAO_FILAS = "nao_filas"

C, R, F, T, CV = "chamados", "requisicao", "filas", "termos", "conversa"

# (conversa, esperado). Conversa = texto (um pedido) ou lista de mensagens
# alternando técnico/assistente, começando pelo técnico.
CASOS = [
    # --- filas (configurar_filas) ---
    ("Configure a fila 2N CATI Sistemas no Assyst", {F}),
    ("configura as filas 2N CATI FCB e 2N CATI Remoto", {F}),
    ("cria a fila 2N CATI TJ pra mim", {F}),
    ("preciso adicionar a fila 2N CATI Demais Capital no meu Assyst", {F}),
    ("monta minhas filas: 2N CATI FCB, 2N CATI Remoto", {F}),
    ("quero a fila 2N CATI Sistemas no Assyst", {F}),
    ("configure o Assyst pra mostrar a fila 2N CATI TJ", {F}),
    ("cadastra o perfil de coluna", {F}),
    ("faz a configuração da fila 2N CATI Remoto", {F}),
    # achados em 08/10 (caíam em "não sei"):
    ("coloca a fila 2N CATI Sistemas no meu menu", {F}),
    ("preciso das filas 2N CATI FCB e Remoto configuradas", {F}),
    # --- chamados ---
    ("resolva o R2479463, instalação feita", {C}),
    ("o chamado da Carla, coloca aguardando fornecedor", {C}),
    ("qual o SLA do S2477461?", {C}),
    ("mostra minha fila", {C}),
    # análise/busca por fila (12/11)
    ("analisa apenas a minha fila", {C}),
    ("analisa a fila do 2N CATI FCB", {C}),
    ("analisa o chamado do Marcos na fila do 2N CATI Demais Capital", {C}),
    # Item B e Itom por fila + técnico (16/11): não é configurar fila
    ("Adiciona o itom nos chamados do Aureliano na fila do 2N CATI Sala de Imagem", {C}),
    ("Corrigi o Item B de todos os chamados do Adriano na fila do 2N CATI FCB", {C}),
    ("coloca o itom nos meus chamados da fila FCB", {C}),
    # retomar_lote (16/11).
    ("retoma o fluxo de base", {C}),
    ("continua aquele desmembramento que parou", {C}),
    ("faz o por ação da baixa de imagem", {C}),
    ("desmembra o R2479463 por ação", {C}),
    ("inicia o atendimento do R2479463", {C}),
    ("programa o R2479463 pra amanhã às 14h, o usuário está em reunião", {C}),
    ("aplica a base de impressora no R2479463", {C}),
    ("retoma o R2479463, o usuário respondeu", {C}),
    ("coloca o S2477461 aguardando o usuário, troquei o teclado", {C}),
    ("adiciona a informação 'aguardando peça' no R2479463", {C}),
    ("o chamado do João está estourado?", {C}),
    ("quantos chamados tem na fila do FCB?", {C}),
    # "tombos" puxa também requisição: aviso esperado (só gasta um pouco mais).
    ("desmembra o R2479463 nos tombos 265287 e 333284", {C}),
    ("fecha o R2479463, troquei o cabo", {C}),
    ("finaliza o chamado do Pedro", {C}),
    ("encerra o S2477461", {C}),
    ("pausa o R2479463 esperando peça da Positivo", {C}),
    ("R2479463: impressora instalada", {C}),
    ("qual o prazo da Maria?", {C}),
    # despacho ao Serviço de Operações (despachar_operacao, 20/10)
    ("Preciso condenar um teclado Positivo SK-6620 de serial 123 para a Operação", {C}),
    ("Preciso mandar a máquina Positivo C6200 de tombo 332451 e serial X1 para a "
     "equipe de Serviço de Operação", {C}),
    ("despacha o monitor do R2479463 pro Serviço de Operações", {C}),
    # atribuição interna (atribuir_chamado, 21/10)
    ("puxa o chamado da Carla pra mim", {C}),
    # triagem (analisar_chamado, 22/10)
    ("analisa o chamado da Carla", {C}),
    ("faz a triagem dos chamados novos", {C}),
    ("confere o item b e o edifício do R2493651", {C}),
    ("escalona pro Polo Iguatu, não consegui acesso remoto", {C}),
    ("encaminha pra fila do TJ pro Gabriel", {C}),
    ("atribui à fila Remoto", {C}),
    # --- requisição ---
    ("abre requisição pros tombos 265287 e 333284, matrícula 5244", {R}),
    ("cria uma requisição de serviço para a matrícula 905245 no edifício FCB", {R}),
    ("preciso de requisições pro patrimônio FCBVCUSTO265287", {R}),
    # plantões (criar_plantoes, 13/10) — "chmados" com erro de digitação é real
    ("Gere os chmados dos plantões do final de semana", {R}),
    ("abre o plantão de sábado e domingo", {R}),
    (["gera os plantões do fim de semana", "Quem fica no Fórum e na Custódia?",
      "Esdras e Francivaldo no sábado, João Arthur e Gabriel no domingo"], {R}),
    # --- termos (gerar_termo, 10/10) ---
    ("Preciso de um termo de não backup para o chamado do Gabriel Dantas que "
     "está na minha fila", {C, T}),
    ("faz o termo de responsabilidade do R2451960", {T}),
    ("gera um termo com backup pra troca de máquina da Carla", {T}),
    ("troca de micro no R2451960, sem backup", {T}),
    (["termo sem backup do R2451960", "Quais máquinas foram trocadas?",
      "saiu Positivo C4400 tombo 263016, entrou Lenovo M75q série PE0FF1XR"], {T}),
    # pedido real de 10/10: "tombo" puxava requisição à toa
    ("Gere um termo de backup para a usuária Sara Beatriz. A máquina é Positivo "
     "C6200 de tombo 313161 de serial 1AM07J43 para entrar a Positivo C4400 de "
     "tombo 264467.", {T}),
    ("faz o termo do R2451960 e abre requisição pro tombo 265287", {T, R}),
    # termo de tarefa de demanda (eventos)
    ("preciso do termo de tarefa de demanda do R2443838", {T}),
    ("gera a demanda do evento do Francisco, a validadora foi a Jeane", {T}),
    ("faz a comprovação de prestação de serviço do evento da ESMEC", {T}),
    (["termo de demanda do R2443838", "Quem foi o validador e o horário?",
      "Jeane, matrícula 901631, das 10h às 16h"], {T}),
    # --- mais de um domínio no mesmo pedido ---
    ("resolve o R2479463 e configura a fila 2N CATI Sistemas", {C, F}),
    ("abre requisição pro tombo 265287 e depois resolve o R2479463", {C, R}),
    # --- não reconhecidos: tem que mandar tudo ---
    # --- conversa solta (21/10): só personalidade, sem ferramentas ---
    ("oi, tudo bem?", {CV}),
    ("obrigado!", {CV}),
    ("bom dia!", {CV}),
    ("valeu, mah", {CV}),
    ("me conta uma piada", {CV}),
    ("você é humano?", {CV}),
    ("bom dia, resolve o R2493414 com a base de rede", {C}),
    (["preciso resolver o R2493414", "qual procedimento?", "valeu, troca de cabo"], {C}),
    ("oi, preciso de ajuda com uma coisa no sistema", None),
    ("sim", None),
    ("o que você sabe fazer?", None),
    # --- fala de fila, mas NÃO é configurar ---
    ("a fila 2N CATI Sistemas está cheia hoje", NAO_FILAS),
    ("quem está na fila do FCB hoje?", NAO_FILAS),
    # --- conversa: a resposta curta herda o domínio do pedido ---
    (["configure a fila 2N CATI Sistemas no Assyst", "Confirma o nome?", "sim"], {F}),
    (["resolve o chamado da Carla", "Achei 2. Qual?", "o primeiro"], {C}),
    (["oi", "Olá! Em que posso ajudar?", "abre requisição pro tombo 265287"], {R}),
]


def _historico(conversa) -> list[dict]:
    if isinstance(conversa, str):
        conversa = [conversa]
    papeis = ("user", "assistant")
    return [{"role": papeis[i % 2], "content": t} for i, t in enumerate(conversa)]


def _avaliar(escolhido, esperado) -> tuple[str, str]:
    """('ok' | 'aviso' | 'erro', detalhe)."""
    if esperado is None:
        return ("ok", "") if escolhido is None else ("erro", "devia mandar tudo")
    if esperado == NAO_FILAS:
        return ("erro", "caiu em filas") if escolhido and F in escolhido else ("ok", "")
    if escolhido is None:
        return "erro", "não reconheceu (mandou tudo)"
    faltam = esperado - escolhido
    if faltam:
        return "erro", f"faltou {sorted(faltam)}"
    extras = escolhido - esperado
    return ("aviso", f"a mais {sorted(extras)}") if extras else ("ok", "")


def main() -> int:
    contagem = {"ok": 0, "aviso": 0, "erro": 0}
    for conversa, esperado in CASOS:
        escolhido = dominios(_historico(conversa))
        situacao, detalhe = _avaliar(escolhido, esperado)
        contagem[situacao] += 1
        if situacao != "ok":
            pedido = conversa if isinstance(conversa, str) else " / ".join(conversa)
            marca = "❌" if situacao == "erro" else "⚠️"
            print(f"{marca} {pedido!r}\n     escolheu {escolhido}, esperado "
                  f"{esperado} — {detalhe}")
    total = len(CASOS)
    print(f"\n{contagem['ok']} de {total} certos · {contagem['aviso']} aviso(s) · "
          f"{contagem['erro']} erro(s)")
    return 1 if contagem["erro"] else 0


if __name__ == "__main__":
    sys.exit(main())
