import json
import os
import ssl
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile

APP_VERSION = "1.1.0"
GITHUB_REPO = "Vinicius2543/MusicFy"
API_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"


def _criar_contexto_ssl() -> ssl.SSLContext:
    """
    Cria um contexto SSL confiável usando certifi (evita CERTIFICATE_VERIFY_FAILED
    em builds empacotados pelo PyInstaller no Windows).
    """
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def _comparar_versoes(versao_remota: str, versao_local: str) -> bool:
    """Retorna True se versao_remota for maior que versao_local."""
    def _parse(v: str):
        v_limpa = v.strip().lstrip("vV")
        partes = []
        for p in v_limpa.split("."):
            try:
                partes.append(int(p))
            except ValueError:
                partes.append(0)
        return tuple(partes)

    return _parse(versao_remota) > _parse(versao_local)


def verificar_atualizacao(timeout: int = 10) -> dict | None:
    """
    Consulta a última Release no GitHub.
    Retorna um dicionário com os dados da atualização se houver versão mais nova,
    ou None caso já esteja atualizado ou ocorra qualquer erro de rede/SSL.
    """
    try:
        req = urllib.request.Request(
            API_URL,
            headers={
                "User-Agent": f"MusicFy/{APP_VERSION}",
                "Accept": "application/vnd.github+json",
            },
        )
        ctx = _criar_contexto_ssl()
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            dados = json.loads(resp.read().decode("utf-8"))

        tag = str(dados.get("tag_name", "")).strip()
        if not tag or not _comparar_versoes(tag, APP_VERSION):
            return None

        assets = dados.get("assets", []) or []
        asset_escolhido = None
        for asset in assets:
            nome = str(asset.get("name", "")).lower()
            if nome.endswith(".zip"):
                asset_escolhido = asset
                break
        if not asset_escolhido:
            for asset in assets:
                nome = str(asset.get("name", "")).lower()
                if nome.endswith(".exe"):
                    asset_escolhido = asset
                    break

        if not asset_escolhido:
            return None

        return {
            "versao": tag.lstrip("vV"),
            "tag": tag,
            "notas": dados.get("body", "") or "Nova versão disponível.",
            "download_url": asset_escolhido.get("browser_download_url", ""),
            "asset_name": asset_escolhido.get("name", ""),
        }
    except Exception:
        # Nunca impede o MusicFy de abrir se estiver offline ou com bloqueio SSL/proxy
        return None


def baixar_e_aplicar_update(
    download_url: str,
    asset_name: str,
    progress_callback=None,
) -> tuple[bool, str]:
    """
    Baixa o .zip (modo --onedir) ou .exe (arquivo único), cria um script .bat
    temporário para substituir os arquivos após fechar o app e reinicia o MusicFy.
    """
    try:
        if not download_url:
            return False, "URL de download inválida."

        temp_dir = tempfile.mkdtemp(prefix="musicfy_update_")
        caminho_arquivo = os.path.join(temp_dir, asset_name)

        req = urllib.request.Request(
            download_url,
            headers={"User-Agent": f"MusicFy/{APP_VERSION}"},
        )
        ctx = _criar_contexto_ssl()
        with urllib.request.urlopen(req, timeout=120, context=ctx) as resp:
            total = int(resp.headers.get("Content-Length", 0) or 0)
            baixado = 0
            with open(caminho_arquivo, "wb") as out:
                while True:
                    chunk = resp.read(131072)
                    if not chunk:
                        break
                    out.write(chunk)
                    baixado += len(chunk)
                    if progress_callback and total > 0:
                        try:
                            progress_callback(baixado / total)
                        except Exception:
                            pass

        app_dir = (
            os.path.dirname(sys.executable)
            if getattr(sys, "frozen", False)
            else os.getcwd()
        )
        exe_atual = sys.executable if getattr(sys, "frozen", False) else ""

        bat_path = os.path.join(temp_dir, "aplicar_update.bat")

        if asset_name.lower().endswith(".zip"):
            extract_dir = os.path.join(temp_dir, "extraido")
            with zipfile.ZipFile(caminho_arquivo, "r") as zf:
                zf.extractall(extract_dir)

            # Se o .zip tiver uma única pasta raiz (ex.: MusicFy/), aponta para dentro dela
            itens = os.listdir(extract_dir)
            origem_dir = extract_dir
            if len(itens) == 1 and os.path.isdir(os.path.join(extract_dir, itens[0])):
                origem_dir = os.path.join(extract_dir, itens[0])

            bat_conteudo = f"""@echo off
timeout /t 2 /nobreak >nul
xcopy /E /Y /I "{origem_dir}\\*" "{app_dir}\\" >nul
start "" "{os.path.join(app_dir, 'MusicFy.exe')}"
rmdir /S /Q "{temp_dir}"
"""
        else:
            destino_exe = exe_atual or os.path.join(app_dir, "MusicFy.exe")
            bat_conteudo = f"""@echo off
timeout /t 2 /nobreak >nul
copy /Y "{caminho_arquivo}" "{destino_exe}" >nul
start "" "{destino_exe}"
rmdir /S /Q "{temp_dir}"
"""

        with open(bat_path, "w", encoding="utf-8") as bf:
            bf.write(bat_conteudo)

        creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        subprocess.Popen(
            ["cmd", "/c", bat_path],
            creationflags=creationflags,
            close_fds=True,
        )
        return True, "Atualização pronta. Reiniciando..."
    except Exception as e:
        return False, f"Falha ao atualizar: {e}"