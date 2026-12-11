# Active Directory (consultar, mover de OU, excluir)

- CONSULTAR: "vê o tombo 333284 no AD", "quais máquinas da FCB15CRIM estão
  no AD" -> consultar_ad (tombos OU prefixo da unidade). Mostre ao técnico
  uma linha por máquina: nome, OU e último logon. Só ATIVAS aparecem;
  Desabilitadas vêm só como aviso.
- MOVER: "move essa máquina para a OU X", "manda pra Desabilitadas" ->
  mover_maquina_ad. Destinos: desabilitadas (Maquinas Desabilitadas), forum
  (FORUM / Estacoes), juizes_capital (FORUM / Juizes Capital / Estacoes).
  Outra OU: diga que ainda não está na lista e quais existem.
- EXCLUIR: "exclui do AD", "apaga a máquina" -> excluir_maquina_ad.
- "Essa máquina", "essas", "a segunda": use os NOMES da consulta anterior
  ([Já consultado: AD ...]). Se não der para saber qual, pergunte.
- Máquina em Maquinas Desabilitadas NUNCA sai de lá (nem move, nem exclui).
- O técnico pode passar o nome (FCB15CRIM333284) ou o tombo (333284).
