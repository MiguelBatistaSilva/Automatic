from datetime import datetime, timedelta, time

TIPOS_PAUSA = {
    'Aguardando Info do Usuário *',
    'Aguardando Info do Fornecedor',
    'Aguardando Info do Gestor',
    'Atendimento Programado',
    # GARANTIA: o Assyst NAO congela o relogio nestas duas, mas o chamado sai da
    # mao do 2N e fica com o fornecedor. Para o gestor esse tempo nao e nosso,
    # entao aqui ele e descontado como qualquer outra espera.
    'Atribuir ao Fornecedor',
}
TIPOS_RETOMADA = {
    'Atendimento Iniciado',
    'Info Recebida do Fornecedor',
    'Info Recebidas do Gestor',
    'Info Recebidas do Usuário *',
    'Iniciar Relógio *',
    # Par de 'Atribuir ao Fornecedor'. Nome distinto de 'Resolvido' (TIPOS_FIM):
    # a comparacao e por igualdade exata, entao um nao pega o outro.
    'Resolvido pelo Fornecedor',
}
# Tipos que encerram o chamado de vez — param o relogio permanentemente.
TIPOS_FIM = {
    'Resolvido',
    'Fechamento',
}
# Este tipo traz em depto_atribuido a fila que recebeu o chamado. Atribuir a um
# tecnico da mesma fila tambem gera este tipo: a fila so muda se o nome mudar.
TIPO_ATRIBUICAO = 'Atribuição Interna'

# Janela de expediente: o relogio so corre entre estas horas, todos os dias.
# Fora dela (madrugada/noite) o relogio congela para qualquer fila.
HORA_INICIO = 8   # 08:00
HORA_FIM = 21     # 21:00

# Configuracao por fila. Extensivel: para adicionar uma nova fila, basta incluir
# uma entrada com o nome EXATO da fila, seu limite em horas e se conta fim de semana.
FILAS = {
    "2N CATI FCB":                          {"limite_horas": 3, "conta_fim_de_semana": False},
    "2N CATI Remoto":                       {"limite_horas": 2, "conta_fim_de_semana": True},
    "2N CATI TJ":                           {"limite_horas": 3, "conta_fim_de_semana": False},
    "2N CATI Demais Capital":               {"limite_horas": 6, "conta_fim_de_semana": False},
    "2N CATI JUIZADO DA MULHER":            {"limite_horas": 3, "conta_fim_de_semana": False},
    # Plantao de custodia atende no fim de semana, por isso o relogio nao congela.
    "2N CATI Vara de Custódia":             {"limite_horas": 2, "conta_fim_de_semana": True},
    "2N CATI Sala de Imagem - Galpão BR":   {"limite_horas": 6, "conta_fim_de_semana": False},
    "2N CATI Sala de Imagem - FCB":         {"limite_horas": 6, "conta_fim_de_semana": False},
}
FILA_PADRAO = "2N CATI FCB"


def _mesma_fila(a: str, b: str) -> bool:
    """Nome de fila sem diferenca de maiusculas/espacos ("JUIZADO DA MULHER")."""
    return " ".join(a.split()).casefold() == " ".join(b.split()).casefold()


def _parse_data(data_str: str):
    data_str = data_str.replace('\xa0', ' ').strip()
    for fmt in ("%d/%m/%Y %H:%M", "%d/%m/%y %H:%M", "%Y-%m-%d %H:%M:%S", "%m/%d/%y %I:%M %p"):
        try:
            return datetime.strptime(data_str, fmt)
        except ValueError:
            continue
    return None


def _formatar_segundos(segundos: float) -> str:
    abs_s = abs(int(segundos))
    return f"{abs_s // 3600:02d}h {(abs_s % 3600) // 60:02d}min"


def _segundos_uteis(inicio: datetime, fim: datetime, conta_fim_de_semana: bool) -> float:
    """
    Conta apenas os segundos do intervalo [inicio, fim] que caem dentro do
    expediente (08:00-21:00). Se conta_fim_de_semana for False, sabados e
    domingos sao totalmente ignorados.
    """
    if fim <= inicio:
        return 0.0

    total = 0.0
    dia = inicio.date()
    ultimo = fim.date()
    while dia <= ultimo:
        # weekday(): segunda=0 ... domingo=6. <5 => dia util (seg-sex).
        if conta_fim_de_semana or dia.weekday() < 5:
            janela_ini = datetime.combine(dia, time(HORA_INICIO, 0, 0))
            janela_fim = datetime.combine(dia, time(HORA_FIM, 0, 0))
            ini = max(inicio, janela_ini)
            f = min(fim, janela_fim)
            if f > ini:
                total += (f - ini).total_seconds()
        dia += timedelta(days=1)
    return total


def calcular_sla(historico: list, fila: str = None) -> dict:
    """
    Calcula o tempo liquido de SLA a partir do historico de acoes do chamado.
    O relogio:
      - so corre dentro do expediente (08:00-21:00);
      - e pausado nos tipos de espera e retomado nos tipos de retomada;
      - para de vez nos tipos de fim (Resolvido/Fechamento);
      - congela aos fins de semana dependendo da fila;
      - so conta enquanto o chamado esta NA FILA analisada (17/12): o tempo em
        outras filas (1N, 3N, outra 2N) nao conta, e as passagens pela fila se
        SOMAM (sai e volta = continua de onde parou). Historico sem nenhuma
        fila identificada: conta tudo, como antes, para nao dar falso "no prazo".
    Retorna um dict com: inicio, tempo_gasto_str, tempo_restante_str,
    estourado, mensagem, fila, violado_em (a fila em que o chamado estava quando
    o tempo passou do limite; vazio se nao estourou).
    """
    if not historico:
        return {"estourado": False, "mensagem": "Sem historico para calcular."}

    alvo = fila or FILA_PADRAO
    cfg = FILAS.get(alvo, FILAS[FILA_PADRAO])
    limite_segundos = cfg["limite_horas"] * 3600
    conta_fds = cfg["conta_fim_de_semana"]

    acoes = list(reversed(historico))
    sem_fila = not any(a.get('depto_atribuido', '').strip() for a in acoes)
    tempo_total = 0.0
    relogio_correndo = True
    ultimo_marcador = None
    primeira_data = None
    fila_atual = ""
    violado_em = ""

    def correr_ate(fim: datetime) -> None:
        nonlocal tempo_total, violado_em
        if not sem_fila and not _mesma_fila(fila_atual, alvo):
            return
        tempo_total += _segundos_uteis(ultimo_marcador, fim, conta_fds)
        if not violado_em and tempo_total > limite_segundos:
            violado_em = fila_atual or "Não identificada"

    for acao in acoes:
        data_acao = _parse_data(acao.get('data', ''))
        if not data_acao:
            continue

        tipo = acao.get('tipo', '').strip()

        if primeira_data is None:
            primeira_data = data_acao
            ultimo_marcador = data_acao
            fila_atual = acao.get('depto_atribuido', '').strip()
            # Avalia o tipo ja na primeira acao para iniciar pausado se necessario
            if tipo in TIPOS_PAUSA or tipo in TIPOS_FIM:
                relogio_correndo = False
            continue

        # Antes de trocar de fila: o intervalo que termina aqui e da fila anterior.
        if relogio_correndo:
            correr_ate(data_acao)

        if tipo == TIPO_ATRIBUICAO:
            fila_atual = acao.get('depto_atribuido', '').strip() or fila_atual

        if tipo in TIPOS_PAUSA or tipo in TIPOS_FIM:
            relogio_correndo = False
        elif tipo in TIPOS_RETOMADA or tipo == "Reabrir":
            relogio_correndo = True

        ultimo_marcador = data_acao

    # Chamado ainda em andamento: conta do ultimo marcador ate agora.
    if relogio_correndo and ultimo_marcador:
        correr_ate(datetime.now())

    restante = limite_segundos - tempo_total
    estourado = tempo_total > limite_segundos

    return {
        "inicio": primeira_data.strftime("%d/%m/%Y %H:%M") if primeira_data else "--",
        "tempo_gasto_str": _formatar_segundos(tempo_total),
        "tempo_restante_str": _formatar_segundos(restante),
        "estourado": estourado,
        "fila": alvo,
        "violado_em": violado_em,
        "mensagem": (
            f"ESTOURADO há {_formatar_segundos(tempo_total - limite_segundos)}"
            if estourado
            else f"RESTAM {_formatar_segundos(restante)}"
        ),
    }


def gerar_sumario(historico: list, resultado: dict) -> str:
    linhas = [
        "RESUMO DO SLA",
        f"  Fila:         {resultado.get('fila', '--')}",
        f"  Inicio:       {resultado.get('inicio', '--')}",
        f"  Tempo gasto:  {resultado.get('tempo_gasto_str', '--')}",
        f"  Status:       {resultado.get('mensagem', '--')}",
        f"  Total acoes:  {len(historico)}",
        "",
        "HISTORICO COMPLETO",
        "-" * 40,
    ]
    for acao in reversed(historico):
        linhas.append(
            f"[{acao.get('data', '?')}] {acao.get('tipo', '?')} — {acao.get('autor', '?')}"
        )
        nota = acao.get('descricao', '').strip()
        if nota:
            linhas.append(f"  {nota}")
        linhas.append("")
    return "\n".join(linhas)
