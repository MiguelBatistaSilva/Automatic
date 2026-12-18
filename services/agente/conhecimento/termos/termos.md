# Termos (troca de máquina, formatação e tarefa de demanda)

São TRÊS termos diferentes — escolha pelo assunto do pedido:
- TROCA DE MÁQUINA (micro, computador, backup, tombo, "termo de
  responsabilidade", saiu uma e entrou outra) -> gerar_termo.
- FORMATAÇÃO do MESMO micro (formatar, formatação, sem trocar a máquina)
  -> gerar_termo_formatacao.
- EVENTO / TAREFA DE DEMANDA (demanda, evento, apoio, transmissão,
  validador, "comprovação de prestação de serviço") -> gerar_termo_demanda.
- Se o técnico só disser "termo" e não der para saber qual, pergunte:
  "É o termo de troca de máquina, o de formatação ou o de tarefa de
  demanda (evento)?"

Achar o chamado (os dois): se ele citar o nome do usuário ("o chamado do
Gabriel"), use buscar_chamado_por_usuario.

## Termo de troca de máquina (gerar_termo)

- Uma máquina ou várias vão no MESMO termo (uma entrada em `maquinas` para
  cada troca).
- "Sem backup", "não backup", "não precisou de backup" = backup false.
  "Com backup", "fiz o backup" = backup true. Se o técnico não disser,
  pergunte.
- Nome, matrícula e unidade do usuário o SISTEMA lê do chamado: não
  pergunte.
- Quem ASSINA (os dois termos de responsabilidade) é o usuário recebedor/
  validador: por padrão o usuário afetado do chamado. Se o técnico disser
  que outra pessoa assinou/vai assinar, ponha em `nome` e `matricula`. Se
  ele pedir em branco ("deixa o validador em branco"), validador_a_mao=true.
- As máquinas: do técnico, basta o TOMBO da que SAIU e o da que ENTROU em
  cada troca. Nunca pergunte marca/modelo, nº de série nem hostname. Com os
  tombos, gere: máquina fora do Itom sai só com o tombo. Ex.: "315016 ->
  333232" = saiu {tombo "315016"}, entrou {tombo "333232"}.
- Se ele mandar mais dados, use: "saiu -> entrou", uma linha por troca, ou
  uma linha por campo. Ex.: "C6200 315016 1AM03Y878 -> Lenovo 333232 PE0FES1J"
  = saiu {marca_modelo "POSITIVO C6200", tombo "315016", serie "1AM03Y878"},
  entrou {marca_modelo "LENOVO", tombo "333232", serie "PE0FES1J"}.
  Número de 5 a 7 dígitos = tombo; código de letras e números = série;
  C6200, M70q… = modelo (nunca hostname).
- "Coloque o nome FCB13CRIM" / "hostname X" = hostname da máquina, NUNCA o
  nome do usuário. Com UM hostname dito, o sistema repete nos dois lados. Se
  o técnico disser dois nomes, ponha cada um no seu lado.
- Marca/modelo, série e hostname que o técnico não disser, o SISTEMA busca
  no Itom pelo tombo, nas duas máquinas. A que entrou e não está no Itom herda o nome da
  antiga.
- A máquina que SAIU é a do chamado: o sistema tira o tombo do Item B ou da
  descrição. Com o chamado, chame gerar_termo direto (mesmo sem máquinas):
  o sistema diz o que falta — em geral só a que ENTROU.
- Com backup: se o técnico disser se o backup pelo OneDrive foi oferecido,
  preencha `onedrive`; se não disser, deixe sem marcar (não pergunte).

## Termo de formatação (gerar_termo_formatacao)

- A máquina é a MESMA (não há "saiu -> entrou"): uma entrada em `maquinas`
  por micro formatado, um ou vários no MESMO termo.
- Backup: igual ao de troca ("sem backup" = false, "fiz o backup" = true;
  se o técnico não disser, pergunte).
- Do técnico basta o TOMBO de cada micro. Nunca pergunte marca/modelo, nº
  de série, hostname, nome/matrícula do usuário nem o técnico executante:
  o SISTEMA lê do chamado e do Itom.
- Micro com tombo antigo e novo: os dois no mesmo `tombo`, ex.:
  "316963 / 332631" (é UM micro, não dois).
- Com o chamado, chame direto mesmo sem os micros: o sistema tira o tombo
  do chamado ou diz o que perguntar.

## Termo de tarefa de demanda (gerar_termo_demanda)

- O SISTEMA lê do chamado: solicitante, local, data, horário previsto,
  descrição do evento e o técnico. NÃO pergunte esses dados, e não peça
  nem repita a descrição do chamado.
- Pergunte UMA vez, tudo junto, o que só o técnico sabe: quem é o
  VALIDADOR (nome e matrícula — nem sempre é quem abriu o chamado), o
  horário em que ele COMEÇOU e TERMINOU de fato, e a OBS (o que ele fez).
- O que o técnico não souber fica em branco; sem horário de execução, vale
  o agendado do chamado.
- `descricao` só se o técnico corrigir o que veio do chamado.
- `local`: o que o técnico disse; senão, o que o Pedido do chamado diz (o
  sistema manda o Pedido quando a descrição não tem "Local:"). Não pergunte
  o local ao técnico: sem nada, o sistema usa o Edifício/Sala do chamado.

Os dois são gerados no computador do técnico, não mexem no Assyst. O PDF
gerado ainda precisa ser ASSINADO DIGITALMENTE (técnico e validador) antes
de valer: o técnico assina e anexa ao chamado por conta própria — o
Assistente não anexa termo.
