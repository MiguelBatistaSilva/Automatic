"""
services/update_service.py — Checagem e download de atualização, sem UI.

Usado pelo `atualizar.py --baixar` (chamado pelo `atualizar_automatic.bat`,
com o app FECHADO — desde 07/10 não há mais atualização pela tela):
  - versao_remota(): lê o version.json publicado no GitHub.
  - baixar_e_preparar(): baixa o zip e extrai para UPDATE_STAGING_DIR (fora
    da árvore do projeto); quem copia por cima do projeto é o atualizar.py.

Tudo por urllib, NÃO requests: na rede do TJCE (inspeção TLS corporativa) o
certificado raiz está no repositório do Windows, que o urllib usa, mas não no
bundle do certifi do requests. O download já tinha migrado por isso; a checagem
de versão continuava no requests e, quando falhava, respondia "nada novo" em
silêncio — agora o erro sobe para quem chamou mostrar.
"""
import json
import os
import shutil
import subprocess
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

from services.paths import UPDATE_STAGING_DIR

VERSION_URL = "https://raw.githubusercontent.com/MiguelBatistaSilva/Automatic/main/version.json"


def versao_maior(remota: str, local: str) -> bool:
    try:
        r = tuple(int(x) for x in remota.strip().split("."))
        l = tuple(int(x) for x in local.strip().split("."))
        return r > l
    except Exception:
        return False


def versao_remota() -> tuple[str, str]:
    """(versão, url do zip) publicadas no GitHub. LEVANTA em erro de rede —
    quem chama decide o que dizer ao técnico."""
    req = urllib.request.Request(VERSION_URL, headers={"User-Agent": "Automatic-Updater"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return data.get("version", ""), data.get("download_url", "")


_VERIFICAR_S = 30 * 60
_ultima_verificacao = (0.0, "")   # (quando, versão nova)


def versao_nova(local: str) -> str:
    """A versão publicada, se for maior que a local; senão "". Para o aviso da tela:
    sem rede, só não avisa. O topo monta a cada página, por isso a consulta é guardada."""
    global _ultima_verificacao
    quando, nova = _ultima_verificacao
    if time.time() - quando < _VERIFICAR_S:
        return nova
    try:
        remota, _ = versao_remota()
        nova = remota if versao_maior(remota, local) else ""
    except Exception:
        nova = ""
    _ultima_verificacao = (time.time(), nova)
    return nova


def _baixar_urllib(url: str) -> Path:
    # urllib (não requests) de propósito: em rede com inspeção TLS
    # corporativa, o certificado raiz costuma já estar confiável no
    # repositório do Windows, mas não no bundle do certifi que o
    # `requests` usa — urllib valida contra o do Windows.
    req = urllib.request.Request(url, headers={"User-Agent": "Automatic-Updater"})
    with urllib.request.urlopen(req, timeout=120) as resp, \
            tempfile.NamedTemporaryFile(delete=False, suffix=".zip") as f:
        while True:
            chunk = resp.read(256 * 1024)
            if not chunk:
                break
            f.write(chunk)
        return Path(f.name)


def _curl_do_windows() -> Path | None:
    p = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "curl.exe"
    return p if p.exists() else None


def _baixar_curl(url: str) -> Path:
    """08/12: plano B do download, com o curl.exe do próprio Windows. Ele valida
    o certificado pelo mecanismo nativo do Windows (Schannel), o mesmo do
    navegador, que completa sozinho a cadeia do certificado da inspeção TLS
    do TJ. Numa máquina sem o emissor intermediário no repositório, o urllib
    falhava com "unable to get local issuer certificate". A verificação
    continua ligada; --ssl-revoke-best-effort só não trava se o servidor de
    revogação da CA da casa não responder."""
    curl = _curl_do_windows()
    if curl is None:
        raise RuntimeError("curl.exe do Windows não encontrado")
    with tempfile.NamedTemporaryFile(delete=False, suffix=".zip") as f:
        destino = Path(f.name)
    r = subprocess.run(
        [str(curl), "-L", "--fail", "-sS", "--ssl-revoke-best-effort",
         "-A", "Automatic-Updater", "--max-time", "300", "-o", str(destino), url],
        capture_output=True, text=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if r.returncode != 0 or not destino.exists() or destino.stat().st_size == 0:
        destino.unlink(missing_ok=True)
        raise RuntimeError((r.stderr or f"curl saiu com código {r.returncode}").strip())
    return destino


def baixar_e_preparar(download_url: str, versao_alvo: str, log) -> bool:
    """Baixa o zip e deixa pronto em UPDATE_STAGING_DIR, com um manifest.json
    dizendo pra qual versão e onde estão os arquivos extraídos. Não mexe no
    projeto — quem aplica de fato é `atualizar.py`, com o app fechado."""
    log(f"Baixando versão {versao_alvo}...", "info")
    zip_path = None
    try:
        zip_path = _baixar_urllib(download_url)
    except Exception as e:
        log(f"Download pelo Python falhou ({e}); tentando pelo curl do Windows...", "info")
        try:
            zip_path = _baixar_curl(download_url)
        except Exception as e2:
            log(f"Falha ao baixar: {e2}", "error")
            return False

    try:
        if UPDATE_STAGING_DIR.exists():
            shutil.rmtree(UPDATE_STAGING_DIR, ignore_errors=True)
        UPDATE_STAGING_DIR.mkdir(parents=True, exist_ok=True)

        with zipfile.ZipFile(zip_path) as z:
            z.extractall(UPDATE_STAGING_DIR)

        # O zip do GitHub extrai numa subpasta tipo "Automatic-main/".
        subdirs = [d for d in UPDATE_STAGING_DIR.iterdir() if d.is_dir()]
        if not subdirs:
            log("Zip extraído sem a pasta esperada.", "error")
            return False

        manifest = {"versao": versao_alvo, "origem": str(subdirs[0])}
        with open(UPDATE_STAGING_DIR / "manifest.json", "w", encoding="utf-8") as mf:
            json.dump(manifest, mf)
    except Exception as e:
        log(f"Falha ao preparar atualização: {e}", "error")
        return False
    finally:
        if zip_path is not None:
            zip_path.unlink(missing_ok=True)

    log(f"Versão {versao_alvo} baixada e pronta para aplicar.", "success")
    return True
