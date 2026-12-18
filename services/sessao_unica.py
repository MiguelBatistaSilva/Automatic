"""
services/sessao_unica.py — Sessão única do usuário (acesso simultâneo, 18/12).

Usuário padrão do TJ não loga em duas máquinas ao mesmo tempo: no login, o
script grava na pasta `\\\\10.1.1.10\\Profiles$\\<matrícula>` (ou CPF) o arquivo
da sessão. DOIS formatos (varredura de 18/12, 2.112 pastas):
  - `1.txt` = "MÁQUINA - mm/dd/aaaa hh:mm:ss"           (≈1.760 pastas);
  - `<MÁQUINA>.txt` = "IP;mm/dd/aaaa hh:mm:ss"           (≈20; às vezes 2 por
    pasta — um por máquina);
  - arquivo VAZIO (≈340): o script de login RECRIA o arquivo a cada ~12 s
    enquanto a sessão dura e só escreve 2 s depois — vazio é, quase sempre,
    esse instante (lido de novo em 3 s). Vazio velho ainda BLOQUEIA o login
    (o script só testa se o arquivo existe).

Procedimento da equipe para liberar ("Acesso simultâneo"):
  1. shutdown -s -t 00 -f -m \\\\<máquina>   (desliga, sem salvar nada)
  2. apagar o .txt da pasta do usuário.
A máquina vem do próprio .txt. Desligada (não responde ao ping): só o passo 2.

Roda com o login do Windows de quem abriu o Jarvis/bot (como o AD): o
shutdown remoto exige que essa conta seja administradora da máquina.
"""

import dataclasses
import datetime
import getpass
import pathlib
import re
import subprocess
import time

PASTA = pathlib.Path(r"\\10.1.1.10\Profiles$")

_RE_LOGIN = re.compile(r"^\d{3,11}$")
_RE_HOST = re.compile(r"^[A-Za-z0-9-]{1,15}$")
_RE_DATA = r"(\d{1,2})/(\d{1,2})/(\d{4})\s+(\d{1,2}:\d{2})"
_RE_LINHA = re.compile(r"^\s*([A-Za-z0-9-]+)\s*-\s*" + _RE_DATA)        # 1.txt
_RE_LINHA_IP = re.compile(r"^\s*([\d.]+)\s*;\s*" + _RE_DATA)            # MÁQUINA.txt


class ErroSessao(Exception):
    pass


@dataclasses.dataclass
class Registro:
    """Um arquivo de sessão da pasta. `maquina` vazia + não `vazio` = formato
    desconhecido (fica como está)."""
    arquivo: str
    maquina: str = ""
    quando: str = ""           # "18/12/2026 08:17"
    ip: str = ""
    vazio: bool = False


@dataclasses.dataclass
class SessaoUsuario:
    login: str                 # nome da pasta (matrícula ou CPF)
    tem_pasta: bool = True
    registros: list[Registro] = dataclasses.field(default_factory=list)

    @property
    def arquivos(self) -> list[str]:
        return [r.arquivo for r in self.registros]

    @property
    def ativos(self) -> list[Registro]:
        """Todo arquivo de sessão bloqueia — mesmo vazio (18/12: o script de
        login só testa se ele existe)."""
        return list(self.registros)

    @property
    def logado(self) -> bool:
        return bool(self.ativos)

    @property
    def maquina(self) -> str:
        return ", ".join(r.maquina for r in self.ativos if r.maquina)


def login_valido(v) -> str:
    """'10.052' / 'mat. 10052' / CPF com pontos -> só os dígitos; '' se inválido."""
    d = re.sub(r"\D", "", str(v or ""))
    return d if _RE_LOGIN.match(d) else ""


def _data(mes: str, dia: str, ano: str, hora: str) -> str:
    """O script grava mês/dia/ano."""
    try:
        return datetime.date(int(ano), int(mes), int(dia)).strftime("%d/%m/%Y") + f" {hora}"
    except ValueError:
        return ""


def _ler_txt(p: pathlib.Path) -> Registro:
    r = Registro(str(p))
    try:
        texto = p.read_bytes()[:500].decode("latin-1").strip()
    except OSError:
        return r
    # MÁQUINA.txt: o nome do arquivo é a máquina (mesmo vazio).
    if p.stem.lower() != "1" and _RE_HOST.match(p.stem):
        r.maquina = p.stem.upper()
    if not texto:
        r.vazio = True
        return r
    m = _RE_LINHA.match(texto)
    if m:
        r.maquina, r.quando = m[1].upper(), _data(*m.groups()[1:])
        return r
    m = _RE_LINHA_IP.match(texto)
    if m:
        r.ip, r.quando = m[1], _data(*m.groups()[1:])
    return r


def ler(login: str) -> SessaoUsuario:
    """A sessão registrada do usuário. ErroSessao = a pasta de perfis não abriu."""
    pasta = PASTA / login
    try:
        if not pasta.is_dir():
            if not PASTA.is_dir():
                raise ErroSessao(f"não consegui abrir {PASTA}")
            return SessaoUsuario(login, tem_pasta=False)
        txts = sorted(p for p in pasta.iterdir() if p.suffix.lower() == ".txt" and p.is_file())
    except OSError as e:
        raise ErroSessao(f"não consegui abrir a pasta de perfis: {e}") from e
    regs = [_ler_txt(p) for p in txts]
    # Vazio recém-gravado = o script reescrevendo (2 s): lê de novo uma vez.
    if any(r.vazio and _recente(r.arquivo) for r in regs):
        time.sleep(3)
        regs = [_ler_txt(pathlib.Path(r.arquivo)) if r.vazio else r for r in regs]
    return SessaoUsuario(login, registros=regs)


def _recente(arquivo: str, segundos: int = 60) -> bool:
    try:
        return time.time() - pathlib.Path(arquivo).stat().st_mtime < segundos
    except OSError:
        return False


def _rodar(cmd: list[str], timeout: int) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, timeout=timeout,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _texto(b: bytes) -> str:
    return (b or b"").decode("cp850", errors="replace").strip()


def responde(maquina: str) -> bool:
    """A máquina responde na rede (1 ping)? Nome inválido = False."""
    if not _RE_HOST.match(maquina or ""):
        return False
    try:
        r = _rodar(["ping", "-n", "1", "-w", "1500", maquina], 10)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return "TTL=" in _texto(r.stdout).upper()


def desligar(maquina: str) -> None:
    """shutdown -s -t 00 -f -m \\\\máquina (o do procedimento). Erro → ErroSessao."""
    if not _RE_HOST.match(maquina or ""):
        raise ErroSessao(f"nome de máquina inválido: {maquina!r}")
    try:
        r = _rodar(["shutdown", "-s", "-t", "00", "-f", "-m", f"\\\\{maquina}"], 60)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ErroSessao(f"o shutdown não respondeu: {e}") from e
    if r.returncode != 0:
        raise ErroSessao(_texto(r.stderr) or _texto(r.stdout) or f"código {r.returncode}")


def apagar(s: SessaoUsuario) -> None:
    """Apaga os .txt da pasta do usuário. Só dentro de PASTA\\<login>."""
    pasta = (PASTA / s.login).resolve()
    for a in s.arquivos:
        p = pathlib.Path(a)
        if p.resolve().parent != pasta or p.suffix.lower() != ".txt":
            raise ErroSessao(f"arquivo fora da pasta do usuário: {a}")
        try:
            p.unlink(missing_ok=True)
        except OSError as e:
            raise ErroSessao(f"não consegui apagar {p.name}: {e}") from e


def registrar(s: SessaoUsuario, acao: str, ok: bool, detalhe: str, usuario: str = "") -> None:
    """Mesmo registro do AD (ad_registro): quem, o quê, em qual máquina."""
    from services.dados import db
    try:
        with db.transacao() as con:
            con.execute(
                "INSERT INTO ad_registro (usuario, acao, maquina, dn, ok, detalhe) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (usuario or getpass.getuser(), acao, s.maquina,
                 f"Profiles$\\{s.login}", int(ok), detalhe))
    except Exception:
        pass   # o registro não pode impedir de dizer o resultado
