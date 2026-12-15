import json
import os

PLAYLISTS_DIR = os.path.join(os.path.expanduser("~"), ".musicfy")
PLAYLISTS_FILE = os.path.join(PLAYLISTS_DIR, "playlists.json")


def load_playlists() -> dict:
    os.makedirs(PLAYLISTS_DIR, exist_ok=True)
    if os.path.exists(PLAYLISTS_FILE):
        try:
            with open(PLAYLISTS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
        except Exception:
            pass
    return {}


def save_playlists(playlists: dict) -> dict:
    os.makedirs(PLAYLISTS_DIR, exist_ok=True)
    try:
        with open(PLAYLISTS_FILE, "w", encoding="utf-8") as f:
            json.dump(playlists, f, indent=4, ensure_ascii=False)
    except Exception:
        pass
    return playlists


def create_playlist(name: str, is_smart: bool = False) -> dict:
    clean_name = name.strip()
    if not clean_name:
        return load_playlists()
    playlists = load_playlists()
    if clean_name not in playlists:
        playlists[clean_name] = {
            "is_smart": is_smart,
            "tracks": [],
        }
        save_playlists(playlists)
    return playlists


def delete_playlist(name: str) -> dict:
    playlists = load_playlists()
    if name in playlists:
        del playlists[name]
        save_playlists(playlists)
    return playlists


def set_playlist_tracks(playlist_name: str, track_paths: list[str]) -> dict:
    """Define a lista ordenada de faixas de uma playlist."""
    playlists = load_playlists()
    if playlist_name in playlists:
        playlists[playlist_name]["tracks"] = [os.path.abspath(p) for p in track_paths]
        save_playlists(playlists)
    return playlists


def add_track_to_playlist(playlist_name: str, track_path: str) -> dict:
    playlists = load_playlists()
    if playlist_name in playlists:
        norm_path = os.path.abspath(track_path)
        existentes = [os.path.abspath(p) for p in playlists[playlist_name]["tracks"]]
        if norm_path not in existentes:
            playlists[playlist_name]["tracks"].append(norm_path)
            save_playlists(playlists)
    return playlists


def remove_track_from_playlist(playlist_name: str, track_path: str) -> dict:
    playlists = load_playlists()
    if playlist_name in playlists:
        norm_path = os.path.abspath(track_path)
        playlists[playlist_name]["tracks"] = [
            p for p in playlists[playlist_name]["tracks"] if os.path.abspath(p) != norm_path
        ]
        save_playlists(playlists)
    return playlists


def move_track_in_playlist(playlist_name: str, track_path: str, direction: int) -> dict:
    """Move a música para cima (direction=-1) ou para baixo (direction=+1) dentro da playlist."""
    playlists = load_playlists()
    if playlist_name not in playlists:
        return playlists

    tracks = playlists[playlist_name]["tracks"]
    norm_target = os.path.abspath(track_path)
    idx = next((i for i, p in enumerate(tracks) if os.path.abspath(p) == norm_target), -1)
    if idx < 0:
        return playlists

    novo_idx = idx + direction
    if 0 <= novo_idx < len(tracks):
        tracks[idx], tracks[novo_idx] = tracks[novo_idx], tracks[idx]
        save_playlists(playlists)
    return playlists


def remove_deleted_track_everywhere(track_path: str) -> dict:
    """Remove o caminho de todas as playlists quando um arquivo é excluído do disco."""
    playlists = load_playlists()
    norm_target = os.path.abspath(track_path)
    alterado = False
    for pl in playlists.values():
        antes = len(pl.get("tracks", []))
        pl["tracks"] = [p for p in pl.get("tracks", []) if os.path.abspath(p) != norm_target]
        if len(pl["tracks"]) != antes:
            alterado = True
    if alterado:
        save_playlists(playlists)
    return playlists


def generate_genre_playlists(all_tracks: list[dict]) -> tuple[dict, int]:
    playlists = load_playlists()
    playlists = {k: v for k, v in playlists.items() if not v.get("is_smart", False)}

    grupos: dict[str, list[str]] = {}
    for tr in all_tracks:
        genero = tr.get("genre", "Outros")
        if genero == "Outros":
            continue
        grupos.setdefault(genero, []).append(os.path.abspath(tr["path"]))

    criadas = 0
    for genero, caminhos in sorted(grupos.items()):
        if caminhos:
            nome_pl = f"Mix {genero}"
            playlists[nome_pl] = {
                "is_smart": True,
                "tracks": caminhos,
            }
            criadas += 1

    save_playlists(playlists)
    return playlists, criadas