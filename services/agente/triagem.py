"""
services/agente/triagem.py — O Assistente olhando o chamado COMO TÉCNICO (22/10).

Regras de triagem no CÓDIGO (a IA só recebe o resultado):
  - Edifício: "Por definir" (ou vazio) -> o edifício sai da Seção do usuário,
    pelo histórico de conhecimento/referencia/edificios.md.
  - Item B: o tombo vem da descrição ("máquina de tombo 332244") -> o técnico
    digita *332244 + TAB no Item B; sem tombo, ou com vários (desmembrar
    depois) -> IC NÃO LOCALIZADO.

A descrição INTEIRA não sai daqui: a IA recebe os tombos achados nela e o
PEDIDO (pedido_seguro: sem o bloco automático de dados pessoais do fim, com
e-mail/CPF/telefone mascarados — decisão do usuário em 22/10).
Nada aqui chuta: sem certeza, devolve as opções para o técnico escolher.
"""

import dataclasses
import re
import unicodedata
from collections import Counter

from services.dados import referencia

POR_DEFINIR = "por definir"
# Vários equipamentos num chamado (regra da equipe, 30/10): vai desmembrar.
# Um FATO, não o passo a passo — com o roteiro inteiro a IA o recitava ao
# técnico (30/10). Vincular e resolver ficam no triagem.md, para a baixa.
SINAL_VARIOS = "vários equipamentos: vai precisar desmembrar (um filho por tombo)"
IC_NAO_LOCALIZADO = "IC NÃO LOCALIZADO"
_EXTERNO = "externo"
_DOMINANTE = 0.75   # 75% dos chamados da seção no mesmo edifício = sugere
_MINIMO = 3         # 02/12: abaixo disso a sugestão pede confirmação


def _chave(s: str) -> str:
    t = unicodedata.normalize("NFD", (s or "").lower())
    return " ".join("".join(c for c in t if unicodedata.category(c) != "Mn").split())


# --------------------------------------------------------------------------- #
# Edifício
# --------------------------------------------------------------------------- #

@dataclasses.dataclass
class Edificio:
    atual: str
    sugerido: str = ""          # preenchido = dá para sugerir
    motivo: str = ""            # "17 de 17 chamados da seção", "pela cidade da fila"...
    opcoes: list[str] = dataclasses.field(default_factory=list)  # ambíguo

    @property
    def por_definir(self) -> bool:
        return not self.atual or POR_DEFINIR in _chave(self.atual)


def _cidades(*textos: str) -> list[str]:
    """Cidade de 'COMARCA DE CRATEUS' (seção) e de '2N CATI Polo Crateús' (fila)."""
    saida = []
    for t in textos:
        m = re.search(r"\b(?:comarca de|polo)\s+(.+)$", _chave(t))
        # Fortaleza tem dezenas de edifícios: a cidade não desempata.
        if m and m[1].strip() != "fortaleza":
            saida.append(m[1].strip())
    return saida


def _contagem(secao: str, grupo: str) -> Counter:
    linhas = [l for l in referencia.edificios() if _chave(l["secao"]) == _chave(secao)]
    do_grupo = [l for l in linhas if grupo and _chave(l["grupo"]) == _chave(grupo)]
    cont: Counter = Counter()
    for l in do_grupo or linhas:
        cont[l["edificio"]] += int(l.get("qtd") or 1)
    return cont


def sugerir_edificio(secao: str, grupo: str = "", atual: str = "", fila: str = "") -> Edificio:
    r = Edificio(atual=atual)
    cont = _contagem(secao, grupo)
    total = sum(cont.values())
    # "Externo" em minoria é ruído (chamado atendido fora, uma vez).
    if len(cont) > 1:
        ext = [e for e in cont if _chave(e) == _EXTERNO]
        if ext and cont[ext[0]] / total < _DOMINANTE:
            total -= cont.pop(ext[0])
    if cont:
        topo, n = cont.most_common(1)[0]
        if n / total >= _DOMINANTE:
            # 02/12: com menos de _MINIMO chamados é palpite — sugere, mas
            # pede confirmação (Castiel e Sentry Mode não corrigem sozinhos).
            pouco = "; poucos chamados, confirme" if n < _MINIMO else ""
            r.sugerido, r.motivo = topo, f"{n} de {total} chamados da seção{pouco}"
            return r
    # Seção ambígua (ou nova): a cidade desempata — primeiro a do nome da
    # seção, depois a da fila (um Polo atende várias comarcas). O Fórum da
    # cidade entra como candidato mesmo fora do histórico da seção (Lanlink
    # em Crateús pode ser o Fórum ou o NAC).
    for origem, texto in (("seção", secao), ("fila", fila)):
        if not cont and origem == "fila":
            break  # seção nova: a fila sozinha não basta
        for c in _cidades(texto):
            batem = [e for e in cont if c in _chave(e)]
            batem += [f for f in _foruns(c) if f not in batem]
            if len(batem) == 1:
                r.sugerido, r.motivo = batem[0], f"pela cidade da {origem}; confirme"
                return r
            if batem:
                r.opcoes = sorted(batem, key=lambda e: -cont.get(e, 0))
                return r
    r.opcoes = [e for e, _ in cont.most_common(6)]
    return r


def _foruns(cidade: str) -> list[str]:
    """'Fórum da Comarca de <cidade>', se esse edifício já apareceu no histórico."""
    return sorted({l["edificio"] for l in referencia.edificios()
                   if _chave(l["edificio"]) == f"forum da comarca de {cidade}"})


# --------------------------------------------------------------------------- #
# Edifício pela descrição (03/12)
# --------------------------------------------------------------------------- #
#
# O Edifício é ONDE o atendimento acontece, não onde a pessoa trabalha: muito
# chamado chega na 2N CATI FCB pela seção (ex.: Sede) e o evento é no FCB. A
# descrição diz o lugar. Só regra, sem IA (decisão dele, 03/12): os nomes do
# catálogo (edificios.md) viram padrões — nome inteiro, a parte que distingue
# ("Clóvis Beviláqua", "Fórum de Sobral", "NAC Sobral", "16ª Unidade do JECC") e
# a sigla, se for única (FCB). Cidade sozinha NÃO conta ("Sobral" pode ser de
# onde a pessoa é). Apelidos fixos em _APELIDOS: acrescente aqui o que faltar.
# Quem usa (Sentry Mode) NÃO corrige sozinho pelo que achar aqui: pede confirmação.

_PALAVRAS_VAZIAS = {"da", "de", "do", "das", "dos", "e"}
# Apelidos que o catálogo não gera sozinho. Chave = nome no catálogo; valores
# em minúsculas sem acento (comparados com _chave do texto).
_APELIDOS: dict[str, list[str]] = {
    "Fórum Clóvis Beviláqua": ["forum clovis", "clovis bevilaqua", "clovis bevilacqua",
                               "forum de fortaleza",
                               "teletrabalho"],   # 03/12: sempre resolvido no FCB
    "Sede Judiciária": ["sede judiciaria", "sede do tj", "sede do tjce", "sede do tribunal",
                        "predio sede", "palacio da justica"],
    "Fórum das Turmas Recursais - Tribunal do Povo": ["turmas recursais", "tribunal do povo"],
    "Juizado da Violência Doméstica e Familiar Contra a Mulher de Fortaleza": [
        "juizado da violencia domestica", "juizado da mulher", "jvdfm"],
    "Arena Castelão": ["castelao"],
    "Depósito Galpão BR": ["galpao br", "deposito galpao", "galpao da br"],
}
_SEM_PADRAO = {"externo"}
FCB = "Fórum Clóvis Beviláqua"
# 03/12: sinalização do FCB por cor de setor ("setor: azul", "setor verde").
_RE_SETOR_FCB = re.compile(
    r"\bsetor\s*:?\s*(?:azul|verde|amarelo|vermelho|laranja|lilas|roxo|rosa|branco|"
    r"cinza|marrom|bege|dourado|prata)\b")
# 03/12: "TJ"/"TJCE" sozinho = Sede Judiciária; não vale em e-mail/site (@tjce.jus.br).
SEDE = "Sede Judiciária"
_RE_TJ = re.compile(r"(?<![\w@.])tj(?:ce)?(?![\w@])(?!\.\w)")


def _norm(texto: str) -> str:
    """_chave + ordinais iguais: 16º/16ª/16o/16 ° -> 16a."""
    k = _chave(texto).replace("º", "a").replace("ª", "a").replace("°", "a")
    return re.sub(r"\b(\d+)\s*[ao]\b", r"\1a", k)


def _sigla(nome: str) -> str:
    """Sigla do nome (Fórum Clóvis Beviláqua -> FCB). Fóruns de comarca e NACs
    não têm: 'FCB' seria também Fórum da Comarca de Barbalha."""
    k = _chave(nome)
    if k.startswith(("forum da comarca", "nac ")) or k[:1].isdigit():
        return ""
    palavras = [w for w in re.split(r"[\s\-–]+", nome.split(" - ")[0])
                if w and _chave(w) not in _PALAVRAS_VAZIAS]
    return "".join(w[0] for w in palavras).upper() if len(palavras) >= 3 else ""


def _padroes_edificio(nome: str) -> list[str]:
    """Trechos (já em _chave) que, achados na descrição, apontam este edifício."""
    k = _norm(nome)
    pads = {k}
    pads.update(_APELIDOS.get(nome, []))
    m = re.match(r"forum da comarca (?:vinculada )?de (.+)$", k)
    if m:
        c = m[1]
        pads.update({f"forum de {c}", f"forum da comarca de {c}", f"comarca de {c}",
                     f"forum da comarca vinculada de {c}", f"forum {c}"})
    m = re.match(r"nac (.+?) - ", k)
    if m:
        c = m[1]
        pads.update({f"nac {c}", f"nac de {c}", f"nac - {c}",
                     f"nucleo de audiencia de custodia de {c}",
                     f"audiencia de custodia de {c}"})
    m = re.match(r"(\d+)a unidade do jecc", k)
    if m:
        n = m[1]
        pads.update({f"{n}a unidade do jecc", f"{n}o jecc", f"{n}a jecc", f"{n} jecc",
                     f"{n}a unidade do juizado especial", f"{n} unidade do jecc",
                     f"{n}a ujecc", f"{n} ujecc"})
        bairro = k.split(" - ", 1)[1] if " - " in k else ""
        if bairro:
            pads.add(f"jecc {bairro}")
            pads.add(f"jecc da {bairro}")
            pads.add(f"jecc do {bairro}")
    return sorted(pads)


_cache_padroes: tuple | None = None


def _todos_padroes() -> tuple[list[tuple[re.Pattern, str]], dict[str, str]]:
    """([(regex do trecho, edifício)], {sigla: edifício}) do catálogo atual."""
    global _cache_padroes
    nomes = [n for n in referencia.nomes_edificios() if _chave(n) not in _SEM_PADRAO]
    if _cache_padroes and _cache_padroes[0] == nomes:
        return _cache_padroes[1], _cache_padroes[2]
    trechos = [(re.compile(r"(?<!\w)" + re.escape(p) + r"(?!\w)"), n)
               for n in nomes for p in _padroes_edificio(n)]
    siglas: dict[str, list[str]] = {}
    for n in nomes:
        sg = _sigla(n)
        if sg:
            siglas.setdefault(sg, []).append(n)
    unicas = {sg: ns[0] for sg, ns in siglas.items() if len(ns) == 1}
    _cache_padroes = (nomes, trechos, unicas)
    return trechos, unicas


def edificios_no_texto(texto: str) -> dict[str, str]:
    """{edifício: trecho achado} dos edifícios que o texto cita."""
    if not texto:
        return {}
    trechos, siglas = _todos_padroes()
    k = _norm(texto)
    achou: dict[str, str] = {}
    for rx, nome in trechos:
        m = rx.search(k)
        if m and (nome not in achou or len(m[0]) > len(achou[nome])):
            achou[nome] = m[0]
    for m in re.finditer(r"\b[a-z]{3,8}\b", k):   # sigla: FCB ou fcb
        nome = siglas.get(m[0].upper())
        if nome and nome not in achou:
            achou[nome] = m[0]
    m = _RE_SETOR_FCB.search(k)
    if m and FCB not in achou:
        achou[FCB] = m[0]
    m = _RE_TJ.search(k)
    if m and not achou:   # genérico ("servidor do TJ"): só vale sozinho
        achou[SEDE] = m[0]
    return achou


def secao_de_fortaleza(secao: str) -> bool:
    """Seção '... da Comarca de Fortaleza' (quase sempre no FCB, mas a pessoa
    pode pedir atendimento fora: só serve para confirmar). 03/12 só varas;
    07/12 qualquer seção (ex.: Gerência de Administração, R2538517)."""
    return "comarca de fortaleza" in _norm(secao)


def edificio_da_descricao(local: str, pedido: str) -> tuple[str, str]:
    """(edifício, trecho) quando a descrição aponta UM edifício; senão ("", "").
    A linha 'Local:' manda; sem ela, o pedido inteiro (sem o bloco de dados
    pessoais: a lotação da pessoa não é onde o atendimento acontece)."""
    for texto in (local, pedido):
        achou = edificios_no_texto(texto)
        if len(achou) == 1:
            return next(iter(achou.items()))
        if achou:
            return "", ""   # cita mais de um: não decide
    return "", ""


# --------------------------------------------------------------------------- #
# Item B (tombo)
# --------------------------------------------------------------------------- #

# "tombo 332244", "tombos: 332244, 332245 e 332246", "patrimônio nº 332244",
# "pat. 332244", "*332244". Só números PERTO da palavra: número solto pode ser
# telefone, matrícula ou CPF.
_RE_GATILHO = re.compile(r"tomb\w*|patrim\w*|\bpat\b\.?|\*(?=\d)", re.I)
# Ponto final logo depois ("Tombo 123456.") vale; ponto entre dígitos não (CPF, data).
# 03/12: zeros à esquerda caem ("0000307680" -> 307680).
_RE_NUMERO = re.compile(r"(?<![\d\-/])(?<!\d\.)0*(\d{5,7})(?![\d\-/])(?!\.\d)")
_RE_CORTE = re.compile(r"[.;:]\s+[A-Za-zÀ-ú]|\n\s*\n")


def tombos_da_descricao(texto: str) -> list[str]:
    achados: list[str] = []
    for m in _RE_GATILHO.finditer(texto or ""):
        trecho = texto[m.end():m.end() + 80]
        corte = _RE_CORTE.search(trecho)
        for n in _RE_NUMERO.findall(trecho[:corte.start()] if corte else trecho):
            if n not in achados:
                achados.append(n)
    return achados


@dataclasses.dataclass
class ItemB:
    atual: str
    tombos: list[str]
    sugerido: str = ""          # o que digitar no Item B ("" = deixar)
    motivo: str = ""


def sugerir_item_b(atual: str, descricao: str) -> ItemB:
    tombos = tombos_da_descricao(descricao)
    r = ItemB(atual=atual, tombos=tombos)
    vazio = not atual.strip()
    if len(tombos) == 1:
        if tombos[0] in atual:
            r.motivo = "Item B já é o tombo da descrição"
        else:
            r.sugerido = f"*{tombos[0]}"
            r.motivo = f"tombo {tombos[0]} na descrição (se não achar: {IC_NAO_LOCALIZADO})"
    elif len(tombos) > 1:
        if vazio:
            r.sugerido = IC_NAO_LOCALIZADO
        r.motivo = f"{len(tombos)} tombos na descrição: desmembrar um chamado por tombo"
    elif vazio:
        r.sugerido = IC_NAO_LOCALIZADO
        r.motivo = "sem tombo na descrição: coletar no atendimento e desmembrar se for mais de um"
    return r


# --------------------------------------------------------------------------- #
# O PEDIDO do usuário (a descrição sem os dados pessoais) — 22/10
# --------------------------------------------------------------------------- #
#
# Todo chamado aberto pelo portal recebe NO FIM um bloco automático com os
# dados do usuário ("Matrícula: 6129 Cargo Efetivo: Nome: ... Telefone ...
# Email ..."). Decisão do usuário (22/10): a IA pode ler o pedido, sem esse
# bloco. Corta no primeiro marcador do bloco e ainda mascara e-mail, CPF e
# telefone que o usuário tenha escrito no texto livre. Nome próprio no texto
# livre ("falar com a Maria") NÃO é detectado.

_RE_BLOCO = re.compile(
    r"\bMatr[íi]cula\s*:|\bCPF\s*:|\bNome\s*:|\bData de Nascimento|\bSetor de Lota",
    re.I)
_MASCARAS = (
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "[e-mail]"),
    (re.compile(r"\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b"), "[cpf]"),
    (re.compile(r"\(?\b\d{2}\)?[\s-]*9?\d{4}[\s-]?\d{4}\b"), "[telefone]"),
    (re.compile(r"\b\d{8,}\b"), "[número]"),
    (re.compile(r"\b(ramal|tel\w*|fone|celular|whats\w*|contato)\s*:?\s*[\d\s()-]{3,}", re.I),
     r"\1 [número] "),
)
_LIMITE_PEDIDO = 600


def pedido_seguro(texto: str) -> str:
    """A descrição até o bloco automático, com e-mail/CPF/telefone mascarados."""
    t = texto or ""
    m = _RE_BLOCO.search(t)
    if m:
        t = t[:m.start()]
    for padrao, troca in _MASCARAS:
        t = padrao.sub(troca, t)
    t = " ".join(t.split())
    return t[:_LIMITE_PEDIDO] + ("…" if len(t) > _LIMITE_PEDIDO else "")


# --------------------------------------------------------------------------- #
# O que é o pedido (tipo, equipamentos) e o que falta — 23/10
# --------------------------------------------------------------------------- #
#
# Palpites por palavra-chave no PEDIDO (sem o bloco de dados pessoais). A IA
# também lê o pedido: aqui é só a pista estruturada, não a palavra final.

_TIPOS = (  # a ordem decide: o 1º que casar
    ("evento", r"\bevento|capacita|treinament|palestra|semin[aá]rio|solenidade|j[uú]ri"
               r"|videoconfer|transmiss[aã]o|apoio t[eé]cnico (para|n[ao]s?) "),
    # Vários equipamentos de uma vez (30/10, S2503433): o caminho é coletar os
    # tombos, desmembrar pelo pai e vincular os filhos (ver SINAL_VARIOS).
    ("desmontagem/mudança", r"desmont|transport|reforma|mudan[cç]a d[aoe]s? (setor|unidade|sede|equip)"
                            r"|recolh\w* (os |de )?equipamentos|remo[cç][aã]o d[eo]s? equipamentos"),
    ("acesso/sistema", r"\bsenha|\bacesso|\blogin|permiss|\bpje\b|\bsaj\b|e-?mail\b|cadastr"
                       r"|certificado digital|\btoken\b"),
    ("manutenção", r"n[aã]o (liga|funciona|imprime|conecta|abre|inicia)|parou|defeito|quebr|lent[ao]"
                   r"|travand|\berro\b|sem (rede|internet|sinal|imagem|som)|queimou|barulho"),
    ("instalação", r"instala|\bligar\b|conectar|montar|configurar|remanej|mudan[cç]a de (sala|local)"
                   r"|troca de (m[aá]quina|computador|equipamento)|\bnov[oa]s? (m[aá]quina|computador|monitor)"),
)
_EQUIPAMENTOS = (  # nome no singular, plural, padrão
    ("computador", "computadores", r"computador(es)?|m[aá]quinas?|\bcpus?\b|desktops?|\bpcs?\b"),
    ("notebook", "notebooks", r"notebooks?|laptops?"),
    ("monitor", "monitores", r"monitor(es)?"),
    ("impressora", "impressoras", r"impressoras?|multifuncion\w*"),
    ("scanner", "scanners", r"scanners?|digitalizador\w*"),
    ("projetor", "projetores", r"projetor(es)?|data ?shows?"),
    ("nobreak", "nobreaks", r"no-?breaks?|estabilizador\w*"),
    ("webcam", "webcams", r"webcams?|c[aâ]meras?"),
    ("telefone", "telefones", r"telefones?|aparelhos? telef\w*"),
    ("TV", "TVs", r"\btvs?\b|televis\w*"),
)
_NUMEROS = {"um": 1, "uma": 1, "dois": 2, "duas": 2, "tres": 3, "três": 3, "quatro": 4,
            "cinco": 5, "seis": 6, "sete": 7, "oito": 8, "nove": 9, "dez": 10}


def tipo_do_pedido(pedido: str) -> str:
    t = (pedido or "").lower()
    for nome, padrao in _TIPOS:
        if re.search(padrao, t):
            return nome
    return ""


def equipamentos(pedido: str) -> dict[str, int]:
    """{'monitor': 2} de "ligar dois monitores". Sem número antes = 1."""
    t = (pedido or "").lower()
    saida: dict[str, int] = {}
    for nome, _, padrao in _EQUIPAMENTOS:
        for m in re.finditer(rf"(?:\b(\d{{1,2}}|{'|'.join(_NUMEROS)})\s+)?(?:\w+\s+)?({padrao})", t):
            n = m[1]
            qtd = int(n) if n and n.isdigit() else _NUMEROS.get(n or "", 1)
            saida[nome] = max(saida.get(nome, 0), qtd)
    return saida


def _texto_equip(eq: dict[str, int]) -> str:
    nomes = {n: (sg, pl) for n, (sg, pl, _) in ((e[0], e) for e in _EQUIPAMENTOS)}
    return ", ".join(f"{q} {nomes[n][1] if q > 1 else nomes[n][0]}" for n, q in eq.items())


# --------------------------------------------------------------------------- #
# Chamado inteiro
# --------------------------------------------------------------------------- #

@dataclasses.dataclass
class Triagem:
    chamado: str
    secao: str
    edificio: Edificio
    item_b: ItemB
    pedido: str = ""            # pedido_seguro(descrição)
    extras: str = ""            # sala, categoria, agendado (da ficha)
    tipo: str = ""              # evento, manutenção, instalação, acesso/sistema
    equipamentos: dict = dataclasses.field(default_factory=dict)
    faltas: list = dataclasses.field(default_factory=list)   # o que falta para atender

    @property
    def varios(self) -> bool:
        """Vários equipamentos: desmontagem/mudança, mais de um equipamento
        ou mais de um tombo — o caminho é o do desmembramento."""
        return (self.tipo == "desmontagem/mudança" or sum(self.equipamentos.values()) > 1
                or len(self.item_b.tombos) > 1)

    def correcoes(self) -> dict[str, str]:
        """Campo -> valor novo, só o que tem sugestão CERTA."""
        c = {}
        if self.edificio.por_definir and self.edificio.sugerido:
            c["edificio"] = self.edificio.sugerido
        if self.item_b.sugerido:
            c["item_b"] = self.item_b.sugerido
        return c

    def resumo(self) -> str:
        """Texto para a IA: seção, edifício, Item B, tombos e o pedido SEM o
        bloco de dados pessoais."""
        e, b = self.edificio, self.item_b
        if not e.por_definir:
            ed = f"Edifício OK ({e.atual})"
            if e.sugerido and _chave(e.sugerido) != _chave(e.atual):
                ed += f"; obs.: a seção costuma ser {e.sugerido} ({e.motivo})"
        elif e.sugerido:
            ed = f"Edifício Por definir -> {e.sugerido} ({e.motivo})"
        elif e.opcoes:
            ed = f"Edifício Por definir; seção ambígua, opções: {' | '.join(e.opcoes)}"
        else:
            ed = "Edifício Por definir; seção sem histórico: perguntar ao técnico"
        ib = f"Item B '{b.atual or 'vazio'}'"
        if b.sugerido:
            ib += f" -> {b.sugerido}"
        if b.motivo:
            ib += f" ({b.motivo})"
        if b.tombos:
            ib += f". Tombos: {', '.join(b.tombos)}"
        extras = f" {self.extras}." if self.extras else ""
        if self.tipo:
            extras += f" Tipo: {self.tipo}."
        if self.equipamentos:
            extras += f" Equipamentos: {_texto_equip(self.equipamentos)}."
        if self.faltas:
            extras += f" FALTA: {'; '.join(self.faltas)}."
        if self.varios:
            extras += f" {SINAL_VARIOS[0].upper()}{SINAL_VARIOS[1:]}."
        pedido = f' Pedido: "{self.pedido}"' if self.pedido else ""
        return f"{self.chamado} (seção {self.secao or '?'}): {ed}. {ib}.{extras}{pedido}"


def triar(chamado: str, campos: dict, descricao: str) -> Triagem:
    """`campos`: secao, grupo, edificio, item_b, fila — lidos da tela."""
    return Triagem(
        chamado=chamado,
        secao=campos.get("secao", ""),
        edificio=sugerir_edificio(campos.get("secao", ""), campos.get("grupo", ""),
                                  campos.get("edificio", ""), campos.get("fila", "")),
        item_b=sugerir_item_b(campos.get("item_b", ""), descricao),
        pedido=pedido_seguro(descricao),
        tipo=tipo_do_pedido(pedido_seguro(descricao)),
        equipamentos=equipamentos(pedido_seguro(descricao)),
    )


def triar_ficha(f) -> Triagem:
    """A triagem de uma services.agente.ficha.Ficha (23/10: todas as ferramentas
    leem o chamado pela ficha)."""
    t = triar(f.numero, {"secao": f.secao, "grupo": f.grupo, "edificio": f.edificio,
                         "item_b": f.item_b, "fila": f.fila}, f.descricao)
    extras = []
    if f.sala:
        extras.append(f"Sala {f.sala}")
    if f.categoria:
        extras.append(f"Categoria {f.categoria}")
    if f.inicio_data:
        extras.append(f"Agendado {f.inicio_data} {f.inicio_hora}"
                      + (f" às {f.fim_hora}" if f.fim_hora else ""))
    t.extras = " · ".join(extras)
    t.faltas = _faltas(t, f)
    return t


def e_demanda(categoria: str) -> bool:
    """Tarefa de Demanda (Categoria 'TD ...' / '... Demanda'): a única em que
    Início e Fim agendado valem — e o relógio fica sempre rodando (30/10)."""
    c = _chave(categoria)
    return "demanda" in c or c.startswith("td ")


def tombo_do_item_b(item_b: str) -> str:
    """'FJE06JECC332154' -> '332154' (o tombo fica no fim do nome do IC)."""
    m = re.search(r"(\d{5,7})\s*$", item_b or "")
    return m[1] if m else ""


def _faltas(t: Triagem, f) -> list[str]:
    """O que falta para atender — o técnico resolve antes de sair."""
    faltas = []
    if t.edificio.por_definir and not t.edificio.sugerido:
        faltas.append("Edifício (seção sem histórico ou ambígua)")
    qtd = sum(t.equipamentos.values())
    if t.tipo in ("manutenção", "instalação", "desmontagem/mudança") and (qtd or t.varios):
        if not t.item_b.tombos:
            faltas.append("tombos (coletar no atendimento)")
        elif len(t.item_b.tombos) < qtd:
            faltas.append(f"tombos: {qtd} equipamento(s) e só {len(t.item_b.tombos)} tombo(s)")
    # Agendamento só existe na Tarefa de Demanda (30/10): nos outros, vazio é normal.
    if e_demanda(f.categoria):
        if not (f.inicio_data and f.fim_data):
            faltas.append("Início e Fim agendado (tarefa de demanda)")
        if not (f.sala and "definir" not in f.sala.lower()):
            faltas.append("Sala da tarefa de demanda")
    return faltas
