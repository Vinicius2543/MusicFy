import json
import os
from utils.helpers import get_default_download_folder

CONFIG_DIR = os.path.join(os.path.expanduser("~"), ".musicfy")
CONFIG_FILE = os.path.join(CONFIG_DIR, "config.json")

DEFAULT_CONFIG = {
    "theme": "dark",
    "output_path": get_default_download_folder(),
    "audio_format": "mp3",
    "bitrate": "320k",
    "use_playlist_subfolder": True,
    "generate_lrc": False,
    "normalize_audio": False,
    "last_tab": "downloader",
    "player_volume": 1.0,
    "shuffle_enabled": False,
    "repeat_mode": "off",
    "last_track_path": "",
    "last_track_pos_ms": 0,
}


def load_config() -> dict:
    """Carrega as preferências salvas do usuário ou retorna os valores padrão."""
    os.makedirs(CONFIG_DIR, exist_ok=True)
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                saved = json.load(f)
                config = DEFAULT_CONFIG.copy()
                config.update(saved)
                return config
        except Exception:
            pass
    return DEFAULT_CONFIG.copy()


def save_config(new_values: dict) -> dict:
    """Mescla e salva as configurações no disco."""
    config = load_config()
    config.update(new_values)
    os.makedirs(CONFIG_DIR, exist_ok=True)
    try:
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=4, ensure_ascii=False)
    except Exception:
        pass
    return config