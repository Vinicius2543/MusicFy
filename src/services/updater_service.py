import json
import os
import subprocess
import sys
import tempfile
import urllib.request
import zipfile

GITHUB_REPO = "Vinicius2543/MusicFy"
APP_VERSION = "1.1.0"
LATEST_RELEASE_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"


def _parse_version(version_str: str) -> tuple[int, ...]:
    limpa = version_str.strip().lstrip("vV")
    partes = []
    for p in limpa.split("."):
        try:
            partes.append(int(p))
        except ValueError:
            partes.append(0)
    return tuple(partes)


def verificar_atualizacao(timeout: int = 5) -> dict | None:
    try:
        req = urllib.request.Request(
            LATEST_RELEASE_URL,
            headers={"User-Agent": "MusicFy-Updater"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status != 200:
                return None
            data = json.loads(resp.read().decode("utf-8"))

        tag = data.get("tag_name", "")
        if not tag or _parse_version(tag) <= _parse_version(APP_VERSION):
            return None

        zip_url = None
        exe_url = None
        for asset in data.get("assets", []):
            nome = (asset.get("name") or "").lower()
            if nome.endswith(".zip"):
                zip_url = asset.get("browser_download_url")
            elif nome.endswith(".exe"):
                exe_url = asset.get("browser_download_url")

        if zip_url:
            return {
                "version": tag,
                "notes": (data.get("body") or "Nova versão disponível.").strip(),
                "download_url": zip_url,
                "type": "zip",
            }

        return {
            "version": tag,
            "notes": (data.get("body") or "Nova versão disponível.").strip(),
            "download_url": exe_url or data.get("html_url"),
            "type": "exe" if exe_url else "page",
        }
    except Exception:
        return None


def baixar_e_aplicar_update(download_url: str, update_type: str = "zip") -> tuple[bool, str]:
    """
    Atualiza o MusicFy automaticamente quando empacotado com PyInstaller:
    - update_type == 'zip': substitui o .exe e todos os outros arquivos da pasta.
    - update_type == 'exe': substitui apenas o arquivo .exe.
    """
    if not getattr(sys, "frozen", False):
        return (
            False,
            "Auto-atualização funciona apenas no executável (.exe). "
            "No modo desenvolvimento, baixe pelo GitHub.",
        )

    exe_atual = os.path.abspath(sys.executable)
    app_dir = os.path.dirname(exe_atual)
    temp_dir = tempfile.gettempdir()
    bat_path = os.path.join(temp_dir, "musicfy_updater.bat")

    try:
        if update_type == "zip":
            zip_path = os.path.join(temp_dir, "MusicFy_update.zip")
            extract_dir = os.path.join(temp_dir, "MusicFy_update_extracted")

            urllib.request.urlretrieve(download_url, zip_path)

            with zipfile.ZipFile(zip_path, "r") as zf:
                zf.extractall(extract_dir)

            # Se o .zip tiver uma única pasta raiz (ex: MusicFy/), usa ela como origem
            itens = os.listdir(extract_dir)
            src_dir = extract_dir
            if len(itens) == 1:
                unico = os.path.join(extract_dir, itens[0])
                if os.path.isdir(unico):
                    src_dir = unico

            script_bat = f"""@echo off
timeout /t 2 /nobreak >nul
xcopy /E /Y /I "{src_dir}\\*" "{app_dir}\\" >nul
rmdir /S /Q "{extract_dir}" >nul
del /Q "{zip_path}" >nul
start "" "{exe_atual}"
del "%~f0"
"""
        else:
            novo_exe = os.path.join(temp_dir, "MusicFy_update.exe")
            urllib.request.urlretrieve(download_url, novo_exe)

            script_bat = f"""@echo off
timeout /t 2 /nobreak >nul
move /y "{novo_exe}" "{exe_atual}" >nul
start "" "{exe_atual}"
del "%~f0"
"""

        with open(bat_path, "w", encoding="utf-8") as f:
            f.write(script_bat)

        subprocess.Popen(
            ["cmd", "/c", bat_path],
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        return True, "Atualizando e reiniciando o MusicFy..."
    except Exception as e:
        return False, f"Erro ao baixar atualização: {e}"