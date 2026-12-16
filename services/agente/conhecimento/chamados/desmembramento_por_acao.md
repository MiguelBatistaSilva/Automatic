# Desmembramento por ação

Modelos do modo "Por ação" da página Desmembramento (16/12): a partir de UM
chamado de referência (ex.: a baixa de imagem e os testes de operacionalidade),
cada tombo dos Dados de Iteração ganha UM chamado filho POR AÇÃO, cada um com a
descrição e a Base de Conhecimento daquela ação, e o Item B com o tombo.

LIDO SÓ PELO CÓDIGO (services/dados/desmembramento_acoes.py). Este arquivo é
o PADRÃO que vem com o Jarvis. O botão "Editar" da página grava a edição só na
máquina de quem editou (banco local); "Voltar ao padrão" volta a este texto.
Para mudar o padrão de todos, edite aqui e publique.

FORMATO: cada tipo é um título `##`; cada ação dele é um `###` seguido de
- base: o nome do artigo, exatamente como está nas Bases de Conhecimento;
- descrição: e, embaixo, o texto com 2 espaços no começo de cada linha.
Na descrição, {{Tombo}} (ou qualquer {{Coluna}} dos Dados de Iteração) é
trocado pelo valor da linha.

## Baixa de Imagem

### Correção de Nomenclatura
- base: BC - Nomenclaturas dos Microcomputadores do Tribunal de Justiça do Estado do Ceará
- descrição:
  Solicito a correção da nomenclatura do equipamento de tombo {{Tombo}}, conforme o padrão do Tribunal.

### Instalação PJeOffice
- base: BC - Atualização do PJe
- descrição:
  Solicito a instalação do PJeOffice no equipamento de tombo {{Tombo}}, após a baixa de imagem.

### Instalação do Agente Itom
- base: BC - Procedimento para desinstalar e instalar o agente itom
- descrição:
  Solicito a instalação do agente Itom no equipamento de tombo {{Tombo}}, após a baixa de imagem.

### Instalação do Kaspersky
- base: BC - Instalação e Atualização do Kaspersky
- descrição:
  Solicito a instalação do Kaspersky no equipamento de tombo {{Tombo}}, após a baixa de imagem.
