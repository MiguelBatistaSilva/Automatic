"""
services/active_directory.py — Máquinas do Active Directory pelo tombo (07/12).

O que a equipe faz no AD: máquina que não tem mais aquele nome é EXCLUÍDA ou
MOVIDA para a OU "Maquinas Desabilitadas"; às vezes também se move para outra
OU (FORUM / Estacoes, Juizes Capital) — ver DESTINOS. Esta é a parte que fala com o AD;
a tela é pages/active_directory.py (back-end em state/active_directory_state.py).

Como fala com o AD: pelo módulo ActiveDirectory do PowerShell (RSAT), com o
login do Windows de quem abriu o app — o AD só deixa o que a conta pode. O
hostname é prefixo do setor + tombo (ex.: FCB13CRIM265550), então a busca é
pelo tombo no nome. Os parâmetros vão ao PowerShell por variável de ambiente
(JSON), nunca colados no script; o tombo só passa se for só dígitos.

Toda alteração fica no banco (tabela ad_registro): quem, quando, o quê, resultado.
"""

import base64
import dataclasses
import datetime
import getpass
import json
import os
import re
import subprocess

from services.dados import db

OU_DESABILITADAS = "OU=Maquinas Desabilitadas,DC=tj,DC=ce,DC=gov,DC=br"

# 07/12: para onde a página deixa mover (chave → OU). As de juiz ficam na
# Estacoes DENTRO de Juizes Capital (é onde estão as que já existem).
DESTINOS: dict[str, str] = {
    "desabilitadas": OU_DESABILITADAS,
    "forum": "OU=Estacoes,OU=FORUM,DC=tj,DC=ce,DC=gov,DC=br",
    "juizes_capital": "OU=Estacoes,OU=Juizes Capital,OU=FORUM,DC=tj,DC=ce,DC=gov,DC=br",
}
_TIMEOUT_S = 120


@dataclasses.dataclass
class Maquina:
    tombo: str
    nome: str
    dn: str
    ou: str             # caminho legível: "FORUM / Estacoes"
    so: str
    ultimo_logon: str   # dd/mm/aaaa hh:mm (atrasa até ~14 dias no AD)
    ativa: bool
    desabilitada: bool  # já está na OU Maquinas Desabilitadas


class ErroAD(Exception):
    pass


def _ou_legivel(dn: str) -> str:
    """CN=X,OU=Estacoes,OU=FORUM,DC=... → "FORUM / Estacoes"."""
    ous = [p[3:] for p in re.split(r"(?<!\\),", dn) if p.upper().startswith("OU=")]
    return " / ".join(reversed(ous)) or "(raiz)"


def _powershell(script: str, params: dict) -> str:
    # 11/12: sem $ProgressPreference, o "Carregando o módulo Active Directory"
    # vinha como XML (CLIXML) no stderr e escondia a mensagem real do erro.
    cabeca = ("$ErrorActionPreference = 'Stop'\n"
              "$ProgressPreference = 'SilentlyContinue'\n"
              "[Console]::OutputEncoding = [Text.Encoding]::UTF8\n"
              "try {\n"
              "  Import-Module ActiveDirectory\n"
              "  $p = $env:AD_PARAMS | ConvertFrom-Json\n")
    rodape = ("\n} catch { [Console]::Error.WriteLine($_.Exception.Message); exit 1 }\n")
    codigo = base64.b64encode((cabeca + script + rodape).encode("utf-16-le")).decode()
    env = dict(os.environ, AD_PARAMS=json.dumps(params))
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", codigo],
            capture_output=True, env=env, timeout=_TIMEOUT_S,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except FileNotFoundError:
        raise ErroAD("PowerShell não encontrado nesta máquina.")
    except subprocess.TimeoutExpired:
        raise ErroAD(f"O AD não respondeu em {_TIMEOUT_S} s.")
    if r.returncode != 0:
        # Fora as linhas de CLIXML ("#< CLIXML" e "<Objs ...>"): sobra a
        # mensagem que o catch do script escreveu.
        linhas = [l.strip() for l in r.stderr.decode("utf-8", "replace").splitlines()
                  if l.strip() and not l.lstrip().startswith(("#< CLIXML", "<Objs", "<Obj"))]
        msg = linhas[-1] if linhas else "erro sem mensagem"
        if "ActiveDirectory" in msg and "module" in msg.lower():
            msg = "Módulo ActiveDirectory (RSAT) não instalado nesta máquina."
        raise ErroAD(msg)
    return r.stdout.decode("utf-8", "replace").strip()


_SCRIPT_BUSCA = r"""
  $r = foreach ($t in $p.tombos) {
    Get-ADComputer -Filter "Name -like '*$t*'" -Properties OperatingSystem,LastLogonDate |
      ForEach-Object {
        [pscustomobject]@{
          tombo = $t; nome = $_.Name; dn = $_.DistinguishedName
          so = [string]$_.OperatingSystem; ativa = [bool]$_.Enabled
          logon = $(if ($_.LastLogonDate) { $_.LastLogonDate.ToString('dd/MM/yyyy HH:mm') } else { '' })
        }
      }
  }
  ConvertTo-Json -InputObject @($r) -Compress -Depth 3
"""


def tombos_do_texto(texto: str) -> list[str]:
    """Números do texto colado (um por linha, vírgula, espaço...), sem repetir."""
    vistos: list[str] = []
    for t in re.findall(r"\d{4,}", texto or ""):
        if t not in vistos:
            vistos.append(t)
    return vistos


def buscar(tombos: list[str]) -> tuple[list[Maquina], list[str]]:
    """Máquinas cujo nome contém cada tombo. Devolve (máquinas, tombos sem máquina)."""
    tombos = [t for t in tombos if t.isdigit()]
    if not tombos:
        return [], []
    saida = _powershell(_SCRIPT_BUSCA, {"tombos": tombos})
    dados = [d for d in (json.loads(saida) if saida else []) if d]
    maquinas = [
        Maquina(tombo=str(d["tombo"]), nome=d["nome"], dn=d["dn"], ou=_ou_legivel(d["dn"]),
                so=d.get("so") or "", ultimo_logon=d.get("logon") or "",
                ativa=bool(d.get("ativa")),
                desabilitada=d["dn"].lower().endswith("," + OU_DESABILITADAS.lower()))
        for d in dados
    ]
    achados = {m.tombo for m in maquinas}
    return maquinas, [t for t in tombos if t not in achados]


# --------------------------------------------------------------------------- #
# Máquinas da unidade pelo prefixo do nome (10/12)
# --------------------------------------------------------------------------- #

# 10/12: sem logon há mais que isto = fora da lista do desmembramento (ele
# vai testar se vale; o LastLogonDate do AD já atrasa até ~14 dias).
DIAS_SEM_LOGON = 60
# Só letras, dígitos e hífen, e ao menos uma letra: vai DENTRO do -Filter do
# PowerShell, e só dígitos ("1234*") viraria busca por tombo, não por unidade.
_RE_PREFIXO = re.compile(r"^(?=.*[A-Z])[A-Z0-9-]{4,20}$")

_SCRIPT_PREFIXO = r"""
  $r = Get-ADComputer -Filter "Name -like '$($p.prefixo)*'" -Properties OperatingSystem,LastLogonDate |
    ForEach-Object {
      [pscustomobject]@{
        nome = $_.Name; dn = $_.DistinguishedName
        so = [string]$_.OperatingSystem; ativa = [bool]$_.Enabled
        logon = $(if ($_.LastLogonDate) { $_.LastLogonDate.ToString('dd/MM/yyyy HH:mm') } else { '' })
      }
    }
  ConvertTo-Json -InputObject @($r) -Compress -Depth 3
"""


@dataclasses.dataclass
class Unidade:
    """As máquinas de um prefixo (ex.: FCB13CRIM), já separadas."""
    prefixo: str
    usar: list[Maquina]          # ativas, com tombo no nome e logon recente
    sem_logon: list[Maquina]     # ativas, mas sem logon há mais de DIAS_SEM_LOGON
    fora_padrao: list[Maquina]   # ativas, mas o nome não termina em número


def prefixo_valido(texto: str) -> str:
    """O prefixo em maiúsculas, ou "" se não serve (ex.: FCB13CRIM)."""
    t = (texto or "").strip().upper()
    return t if _RE_PREFIXO.match(t) else ""


def buscar_por_prefixo(prefixo: str) -> list[Maquina]:
    """Todas as contas cujo nome começa pelo prefixo (inclusive Desabilitadas).
    O tombo é o número no fim do nome ("" se o nome não termina em número)."""
    prefixo = prefixo_valido(prefixo)
    if not prefixo:
        raise ErroAD("Prefixo inválido (só letras, números e hífen; ex.: FCB13CRIM).")
    saida = _powershell(_SCRIPT_PREFIXO, {"prefixo": prefixo})
    maquinas = []
    for d in (json.loads(saida) if saida else []):
        if not d:
            continue
        resto = d["nome"][len(prefixo):]
        m = re.search(r"(\d{4,})$", resto)
        maquinas.append(Maquina(
            tombo=m.group(1) if m else "", nome=d["nome"], dn=d["dn"],
            ou=_ou_legivel(d["dn"]), so=d.get("so") or "",
            ultimo_logon=d.get("logon") or "", ativa=bool(d.get("ativa")),
            desabilitada=d["dn"].lower().endswith("," + OU_DESABILITADAS.lower())))
    return sorted(maquinas, key=lambda m: m.nome)


# --------------------------------------------------------------------------- #
# Máquina pelo NOME exato (10/12, Castiel: "move a FCB15CRIM333284 para...")
# --------------------------------------------------------------------------- #

# Nome de computador no AD: até 15 caracteres, letras/dígitos/hífen, ao menos
# uma letra (vai dentro do -Filter do PowerShell).
_RE_NOME = re.compile(r"^(?=.*[A-Z])[A-Z0-9-]{2,15}$")

_SCRIPT_NOMES = r"""
  $r = foreach ($n in $p.nomes) {
    Get-ADComputer -Filter "Name -eq '$n'" -Properties OperatingSystem,LastLogonDate |
      ForEach-Object {
        [pscustomobject]@{
          nome = $_.Name; dn = $_.DistinguishedName
          so = [string]$_.OperatingSystem; ativa = [bool]$_.Enabled
          logon = $(if ($_.LastLogonDate) { $_.LastLogonDate.ToString('dd/MM/yyyy HH:mm') } else { '' })
        }
      }
  }
  ConvertTo-Json -InputObject @($r) -Compress -Depth 3
"""


# Usuário pelo login (21/12, cartão do liberar_sessao): nome e setor.
_SCRIPT_USUARIOS = r"""
  $r = foreach ($l in $p.logins) {
    Get-ADUser -Filter "SamAccountName -eq '$l'" -Properties DisplayName,Department |
      ForEach-Object {
        [pscustomobject]@{ login = $l; nome = [string]$_.DisplayName; setor = [string]$_.Department }
      }
  }
  ConvertTo-Json -InputObject @($r) -Compress -Depth 3
"""


def usuarios(logins: list[str]) -> dict[str, tuple[str, str]]:
    """login → (nome, setor), só os achados. Login só com dígitos (vai no -Filter).
    Só leitura; ErroAD se o AD não responder."""
    logins = [l for l in logins if re.fullmatch(r"\d{3,11}", l or "")]
    if not logins:
        return {}
    saida = _powershell(_SCRIPT_USUARIOS, {"logins": logins})
    return {d["login"]: (d.get("nome") or "", d.get("setor") or "")
            for d in (json.loads(saida) if saida else []) if d}


def nome_valido(texto: str) -> str:
    """O nome em maiúsculas, ou "" se não serve (ex.: FCB15CRIM333284)."""
    t = (texto or "").strip().upper()
    return t if _RE_NOME.match(t) else ""


def buscar_por_nome(nomes: list[str]) -> dict[str, Maquina]:
    """nome → Máquina, só os que existem no AD (nome inválido é ignorado)."""
    nomes = [n for n in map(nome_valido, nomes) if n]
    if not nomes:
        return {}
    saida = _powershell(_SCRIPT_NOMES, {"nomes": nomes})
    achadas = {}
    for d in (json.loads(saida) if saida else []):
        if not d:
            continue
        t = re.search(r"(\d{4,})$", d["nome"])
        achadas[d["nome"].upper()] = Maquina(
            tombo=t.group(1)[-6:] if t else "", nome=d["nome"], dn=d["dn"],
            ou=_ou_legivel(d["dn"]), so=d.get("so") or "",
            ultimo_logon=d.get("logon") or "", ativa=bool(d.get("ativa")),
            desabilitada=d["dn"].lower().endswith("," + OU_DESABILITADAS.lower()))
    return achadas


def _dias_sem_logon(m: Maquina) -> "int | None":
    try:
        quando = datetime.datetime.strptime(m.ultimo_logon, "%d/%m/%Y %H:%M")
    except ValueError:
        return None   # nunca logou (ou formato inesperado)
    return (datetime.datetime.now() - quando).days


def maquinas_da_unidade(prefixo: str, dias: int = DIAS_SEM_LOGON) -> Unidade:
    """As máquinas ATIVAS do prefixo: fora as de Maquinas Desabilitadas e as
    contas desativadas. Separa as sem logon recente e as de nome fora do padrão."""
    usar, sem_logon, fora = [], [], []
    for m in buscar_por_prefixo(prefixo):
        if m.desabilitada or not m.ativa:
            continue
        d = _dias_sem_logon(m)
        if d is None or d > dias:
            sem_logon.append(m)
        elif not m.tombo:
            fora.append(m)
        else:
            usar.append(m)
    return Unidade(prefixo_valido(prefixo), usar, sem_logon, fora)


_SCRIPT_ACAO = r"""
  $c = Get-ADComputer -Identity $p.dn
  if ($p.acao -eq 'mover') {
    Move-ADObject -Identity $c.ObjectGUID -TargetPath $p.destino
  } elseif ($p.acao -eq 'excluir') {
    Remove-ADComputer -Identity $c.ObjectGUID -Confirm:$false
  } else { throw "Ação desconhecida: $($p.acao)" }
  'OK'
"""


def _registrar(m: Maquina, acao: str, ok: bool, detalhe: str, usuario: str = "") -> None:
    try:
        with db.transacao() as con:
            con.execute(
                "INSERT INTO ad_registro (usuario, acao, maquina, dn, ok, detalhe) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (usuario or getpass.getuser(), acao, m.nome, m.dn, int(ok), detalhe),
            )
    except Exception:
        pass   # o registro não pode impedir de dizer o resultado na tela


def nome_destino(chave: str) -> str:
    """ "juizes_capital" → "FORUM / Juizes Capital / Estacoes"."""
    return _ou_legivel("CN=x," + DESTINOS[chave])


def ja_no_destino(m: Maquina, chave: str) -> bool:
    return m.dn.lower().endswith("," + DESTINOS[chave].lower())


def mover(m: Maquina, chave: str, usuario: str = "") -> None:
    """Move a conta da máquina para a OU do destino (DESTINOS). Erro → ErroAD.
    `usuario`: quem pediu, no registro (o Castiel passa o técnico; vazio =
    login do Windows)."""
    destino = DESTINOS[chave]
    if ja_no_destino(m, chave):
        raise ErroAD(f"já está em {nome_destino(chave)}")
    _executar(m, "mover", {"destino": destino}, usuario)


def excluir(m: Maquina, usuario: str = "") -> None:
    """Apaga a conta da máquina do AD. Erro → ErroAD."""
    _executar(m, "excluir", {}, usuario)


def _executar(m: Maquina, acao: str, extra: dict, usuario: str = "") -> None:
    try:
        _powershell(_SCRIPT_ACAO, {"acao": acao, "dn": m.dn, **extra})
    except ErroAD as e:
        _registrar(m, acao, False, str(e), usuario)
        raise
    _registrar(m, acao, True, extra.get("destino", ""), usuario)
