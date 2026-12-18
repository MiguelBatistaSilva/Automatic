"""
services/termos/modelo.py — Os DADOS de um Termo de Responsabilidade (10/10).

Um modelo só para os três termos que existiam em planilha:
  - todas as máquinas numa tabela e as declarações depois, em letra menor;
  - UM bloco no fim com quem assina (18/12): o usuário recebedor/validador —
    nome, matrícula e assinatura juntos (antes o nome ia no topo com 1 troca);
  - `backup` muda só o texto da declaração (com / sem backup e restore).
Termo de FORMATAÇÃO (18/12): `formatacao=True`. A máquina é a mesma (não há
desinstalada/instalada): vai uma lista de `maquinas`, uma linha por micro, e
o técnico executante (nome e matrícula). Sem a declaração da trava.
Campo vazio sai em branco no documento, para preencher à mão.
"""

import dataclasses
import datetime


@dataclasses.dataclass
class Equipamento:
    marca_modelo: str = ""
    tombo: str = ""
    serie: str = ""
    hostname: str = ""


@dataclasses.dataclass
class Pessoa:
    nome: str = ""
    matricula: str = ""


@dataclasses.dataclass
class Troca:
    desinstalada: Equipamento = dataclasses.field(default_factory=Equipamento)
    instalada: Equipamento = dataclasses.field(default_factory=Equipamento)


@dataclasses.dataclass
class Termo:
    backup: bool                      # True = COM backup e restore
    unidade: str = ""
    chamado: str = ""
    data: "datetime.date | None" = None
    trocas: list[Troca] = dataclasses.field(default_factory=lambda: [Troca()])
    # Quem recebeu/acompanhou o serviço — assina o termo (uma vez só).
    recebedor: Pessoa = dataclasses.field(default_factory=Pessoa)
    trava: bool = True                # declaração da trava de segurança
    onedrive: "bool | None" = None    # só no COM backup; None = não marcado
    observacoes: str = ""
    # Formatação (18/12): uma linha por micro + quem executou.
    formatacao: bool = False
    maquinas: list[Equipamento] = dataclasses.field(default_factory=lambda: [Equipamento()])
    tecnico: Pessoa = dataclasses.field(default_factory=Pessoa)

    @property
    def varias(self) -> bool:
        return len(self.maquinas if self.formatacao else self.trocas) > 1

    @property
    def titulo(self) -> str:
        if self.formatacao:
            return "Termo de Responsabilidade de Formatação"
        return "Termo de Responsabilidade de Instalação"

    @property
    def subtitulo(self) -> str:
        return "Com backup e restore" if self.backup else "Sem backup e restore"
