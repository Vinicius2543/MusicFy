import os
from pathlib import Path


def get_default_download_folder() -> str:
    """Retorna o caminho absoluto padrão para a pasta Downloads do usuário."""
    home = Path.home()
    download_folder = home / "Downloads"

    if download_folder.exists() and download_folder.is_dir():
        return str(download_folder)

    # Fallback caso a pasta não exista por algum motivo
    return str(home)