import base64
import json
import os
import re
from urllib.parse import quote
from urllib.request import Request, urlopen
from mutagen import File as MutagenFile
from mutagen.id3 import ID3, ID3NoHeaderError, TCON
from mutagen.mp4 import MP4

YOUTUBE_GENERIC_CATEGORIES = {
    "people & blogs",
    "entertainment",
    "music",
    "comedy",
    "gaming",
    "education",
    "howto & style",
    "film & animation",
    "news & politics",
    "science & technology",
    "nonprofits & activism",
    "pets & animals",
    "autos & vehicles",
    "travel & events",
    "sports",
    "outros",
    "",
}

# Macro-gêneros padronizados para evitar dezenas de playlists quase iguais
GENRE_NORMALIZATION_MAP = {
    # Eletrônica
    "dance": "Eletrônica",
    "electronic": "Eletrônica",
    "electronica": "Eletrônica",
    "dance/electronic": "Eletrônica",
    "house": "Eletrônica",
    "deep house": "Eletrônica",
    "techno": "Eletrônica",
    "dubstep": "Eletrônica",
    "bass": "Eletrônica",
    "future bass": "Eletrônica",
    "drum & bass": "Eletrônica",
    "trance": "Eletrônica",
    "edm": "Eletrônica",
    "phonk": "Eletrônica",
    "lo-fi": "Eletrônica",
    "lofi": "Eletrônica",
    # Trap / Rap
    "hip-hop/rap": "Trap / Rap",
    "hip hop/rap": "Trap / Rap",
    "hip-hop": "Trap / Rap",
    "hip hop": "Trap / Rap",
    "rap": "Trap / Rap",
    "trap": "Trap / Rap",
    "alternative rap": "Trap / Rap",
    "drill": "Trap / Rap",
    # Gospel
    "christian & gospel": "Gospel",
    "christian": "Gospel",
    "christian pop": "Gospel",
    "christian rock": "Gospel",
    "gospel": "Gospel",
    "worship": "Gospel",
    # Funk
    "baile funk": "Funk",
    "funk": "Funk",
    "funk / remix": "Funk",
    "funk carioca": "Funk",
    "brazilian funk": "Funk",
    "mandelao": "Funk",
    "mandelão": "Funk",
    # Brasileiras
    "brazilian": "MPB / Brasileira",
    "mpb": "MPB / Brasileira",
    "forró": "Forró / Piseiro",
    "forro": "Forró / Piseiro",
    "piseiro": "Forró / Piseiro",
    "sertanejo": "Sertanejo",
    "arrocha": "Sertanejo",
    "pagode": "Pagode / Samba",
    "samba": "Pagode / Samba",
    # Rock / Alternativo
    "alternative": "Rock / Alternativo",
    "indie": "Rock / Alternativo",
    "indie pop": "Rock / Alternativo",
    "indie rock": "Rock / Alternativo",
    "alt-rock": "Rock / Alternativo",
    "rock": "Rock / Alternativo",
    "hard rock": "Rock / Alternativo",
    "metal": "Rock / Alternativo",
    "punk": "Rock / Alternativo",
    # Pop
    "pop": "Pop",
    "k-pop": "Pop",
    "j-pop": "Pop",
    "synth-pop": "Pop",
    "dream pop": "Pop",
    "r&b/soul": "R&B / Soul",
    "r&b": "R&B / Soul",
    "soul": "R&B / Soul",
    # Outros comuns
    "anime": "Anime / Trilhas",
    "soundtrack": "Anime / Trilhas",
    "folk": "Folk / Acústico",
    "children's music": "Outros",
    "childrens music": "Outros",
}

LOCAL_GENRE_FALLBACK = {
    "Trap / Rap": [
        "trap", "rap", "hip hop", "hip-hop", "drill", "veigh", "thiagoveigh",
        "matue", "matuê", "teto", "wiu", "kyan", "orochi", "poze", "cabelinho",
        "kayblack", "vulgo fk", "djonga", "bk", "baco", "l7nnon", "filipe ret",
        "hariel", "ryan sp", "travis scott", "drake", "kendrick", "future",
    ],
    "Funk": [
        "funk", "baile", "mandelão", "mandelao", "mtg", "jeito bandido",
        "anitta", "ludmilla", "kevinho", "livinho", "pedrin", "dennis dj",
        "pedro sampaio", "mc ",
    ],
    "Gospel": [
        "gospel", "worship", "louvor", "adoração", "adoracao", "fernandinho",
        "aline barros", "morada", "gabriel guedes", "isadora pompeo",
        "gabriela rocha", "anderson freire", "diante do trono", "fhop",
    ],
    "Sertanejo": [
        "sertanejo", "modão", "modao", "arrocha", "henrique & juliano",
        "jorge & mateus", "gusttavo lima", "marília mendonça", "luan santana",
        "ana castela", "simone mendes",
    ],
    "Pop": [
        "pop", "taylor swift", "dua lipa", "the weeknd", "ariana grande",
        "justin bieber", "bruno mars", "billie eilish", "coldplay", "jão",
        "sub urban",
    ],
    "Rock / Alternativo": [
        "rock", "metal", "punk", "indie", "linkin park", "nirvana", "metallica",
        "queen", "arctic monkeys", "imagine dragons", "charlie brown jr",
    ],
    "Eletrônica": [
        "electronic", "eletronica", "eletrônica", "edm", "house", "techno",
        "lofi", "lo-fi", "phonk", "alok", "vintage culture", "kvsh",
        "marshmello", "david guetta", "calvin harris", "alan walker", "skrillex",
    ],
}


def normalizar_nome_genero(genero_raw: str) -> str:
    """Padroniza e agrupa nomes de gêneros em macro-categorias consistentes em português."""
    chave = genero_raw.strip().lower()
    if chave in GENRE_NORMALIZATION_MAP:
        return GENRE_NORMALIZATION_MAP[chave]
    # Checagem parcial para subgêneros compostos (ex: "Brazilian Trap", "Dark Pop")
    for padrao, macro in GENRE_NORMALIZATION_MAP.items():
        if padrao in chave:
            return macro
    return "Outros"


def _classificar_fallback_local(titulo: str, artista: str) -> str:
    txt = f"{artista} {titulo}".lower()
    for genero, termos in LOCAL_GENRE_FALLBACK.items():
        if any(t in txt for t in termos):
            return genero
    return "Outros"


def consultar_genero_online(titulo: str, artista: str) -> str | None:
    """Consulta a iTunes Search API (pública e gratuita) para obter o gênero oficial."""
    titulo_limpo = re.sub(r"#\S+", "", titulo)
    titulo_limpo = re.sub(
        r"\b(official|video|audio|lyrics|letra|clipe|oficial|previa|prévia|shorts|hd|4k)\b",
        "",
        titulo_limpo,
        flags=re.IGNORECASE,
    )
    titulo_limpo = re.sub(r"[\[\]\(\)\|]", " ", titulo_limpo)
    titulo_limpo = re.sub(r"\s+", " ", titulo_limpo).strip()

    artista_limpo = (
        ""
        if artista.lower() in ("desconhecido", "unknown")
        else re.split(r"[/,&]", artista)[0].strip()
    )

    consultas = []
    if artista_limpo and titulo_limpo:
        consultas.append(f"{artista_limpo} {titulo_limpo}")
    if artista_limpo:
        consultas.append(artista_limpo)
    if titulo_limpo:
        consultas.append(titulo_limpo)

    for termo in consultas:
        try:
            url = f"https://itunes.apple.com/search?term={quote(termo)}&entity=song&limit=1"
            req = Request(url, headers={"User-Agent": "MusicFy/1.1"})
            with urlopen(req, timeout=4) as resp:
                dados = json.loads(resp.read().decode("utf-8"))
            results = dados.get("results", [])
            if results and results[0].get("primaryGenreName"):
                return normalizar_nome_genero(str(results[0]["primaryGenreName"]))
        except Exception:
            continue

    return None


def gravar_genero_no_arquivo(file_path: str, genero: str):
    """Grava o gênero direto no frame ID3 TCON (.mp3) ou atom ©gen (.m4a)."""
    try:
        ext = os.path.splitext(file_path)[1].lower()
        if ext == ".mp3":
            try:
                tags = ID3(file_path)
            except ID3NoHeaderError:
                tags = ID3()
            tags.delall("TCON")
            tags.add(TCON(encoding=3, text=genero))
            tags.save(file_path, v2_version=3)
        elif ext == ".m4a":
            audio = MP4(file_path)
            if audio.tags is not None:
                audio.tags["\xa9gen"] = [genero]
                audio.save()
    except Exception:
        pass


def enriquecer_generos_biblioteca(tracks: list[dict]) -> list[dict]:
    """Identifica via API online (com fallback local) e grava permanentemente no arquivo."""
    for tr in tracks:
        genero_atual = (tr.get("genre") or "").strip()
        if genero_atual and genero_atual != "Outros":
            normalizado = normalizar_nome_genero(genero_atual)
            if normalizado != genero_atual:
                tr["genre"] = normalizado
                gravar_genero_no_arquivo(tr["path"], normalizado)
                continue

        descoberto = consultar_genero_online(tr["title"], tr["artist"])
        if not descoberto or descoberto == "Outros":
            descoberto = _classificar_fallback_local(tr["title"], tr["artist"])
        if descoberto and descoberto != "Outros":
            tr["genre"] = descoberto
            gravar_genero_no_arquivo(tr["path"], descoberto)
    return tracks


def _formatar_duracao(segundos: float) -> str:
    if not segundos or segundos <= 0:
        return "--:--"
    total = int(segundos)
    mins, secs = divmod(total, 60)
    return f"{mins:02d}:{secs:02d}"


def _extrair_capa_base64(caminho: str) -> str | None:
    try:
        ext = os.path.splitext(caminho)[1].lower()
        if ext == ".mp3":
            tags = ID3(caminho)
            for key in tags.keys():
                if key.startswith("APIC"):
                    return base64.b64encode(tags[key].data).decode("ascii")
        elif ext == ".m4a":
            audio = MP4(caminho)
            if audio.tags and "covr" in audio.tags:
                covers = audio.tags["covr"]
                if covers:
                    return base64.b64encode(bytes(covers[0])).decode("ascii")
    except Exception:
        pass
    return None


def scan_music_library(root_folder: str) -> list[dict]:
    tracks = []
    if not root_folder or not os.path.isdir(root_folder):
        return tracks

    for root, _, files in os.walk(root_folder):
        for fname in files:
            ext = os.path.splitext(fname)[1].lower()
            if ext not in (".mp3", ".m4a"):
                continue

            full_path = os.path.join(root, fname)
            rel_folder = os.path.relpath(root, root_folder)
            pasta_nome = "Raiz" if rel_folder == "." else rel_folder

            titulo = os.path.splitext(fname)[0]
            artista = "Desconhecido"
            album = ""
            raw_genre = ""
            duracao_str = "--:--"
            duracao_ms = 0
            mtime = 0.0

            try:
                mtime = os.path.getmtime(full_path)
                audio = MutagenFile(full_path, easy=True)
                if audio:
                    if audio.info and getattr(audio.info, "length", None):
                        duracao_str = _formatar_duracao(audio.info.length)
                        duracao_ms = int(audio.info.length * 1000)
                    if audio.tags:
                        t_list = audio.tags.get("title")
                        a_list = audio.tags.get("artist")
                        alb_list = audio.tags.get("album")
                        g_list = audio.tags.get("genre")
                        if t_list:
                            titulo = str(t_list[0])
                        if a_list:
                            artista = str(a_list[0])
                        if alb_list:
                            album = str(alb_list[0])
                        if g_list:
                            raw_genre = str(g_list[0])
            except Exception:
                pass

            lrc_path = os.path.splitext(full_path)[0] + ".lrc"
            tag_limpa = raw_genre.strip()
            if tag_limpa.lower() in YOUTUBE_GENERIC_CATEGORIES:
                genero_final = _classificar_fallback_local(titulo, artista)
            else:
                genero_final = normalizar_nome_genero(tag_limpa)

            tracks.append(
                {
                    "path": full_path,
                    "filename": fname,
                    "title": titulo,
                    "artist": artista,
                    "album": album,
                    "genre": genero_final,
                    "folder": pasta_nome,
                    "ext": ext.replace(".", "").upper(),
                    "duration": duracao_str,
                    "duration_ms": duracao_ms,
                    "has_lrc": os.path.exists(lrc_path),
                    "lrc_path": lrc_path,
                    "mtime": mtime,
                }
            )

    tracks.sort(key=lambda x: x["mtime"], reverse=True)
    return tracks


def get_track_cover(file_path: str) -> str | None:
    return _extrair_capa_base64(file_path)


def parse_lrc_file(lrc_path: str) -> list[tuple[int, str]]:
    if not lrc_path or not os.path.exists(lrc_path):
        return []

    linhas_lrc = []
    regex_time = re.compile(r"\[(\d+):(\d+(?:\.\d+)?)\]")

    try:
        with open(lrc_path, "r", encoding="utf-8", errors="replace") as f:
            for raw_line in f:
                matches = list(regex_time.finditer(raw_line))
                if not matches:
                    continue
                texto = regex_time.sub("", raw_line).strip()
                if not texto:
                    texto = "♪"
                for m in matches:
                    mins = int(m.group(1))
                    secs = float(m.group(2))
                    ms = int((mins * 60 + secs) * 1000)
                    linhas_lrc.append((ms, texto))
    except Exception:
        return []

    linhas_lrc.sort(key=lambda x: x[0])
    return linhas_lrc


def atualizar_metadados_arquivo(
    file_path: str,
    novo_titulo: str,
    novo_artista: str,
    novo_genero: str,
    nova_capa_path: str | None = None,
) -> tuple[bool, str]:
    """Atualiza Título, Artista, Gênero e opcionalmente embute uma nova capa (.jpg/.png)."""
    try:
        from mutagen.id3 import APIC, TALB, TCON, TIT2, TPE1

        ext = os.path.splitext(file_path)[1].lower()
        if ext == ".mp3":
            try:
                tags = ID3(file_path)
            except ID3NoHeaderError:
                tags = ID3()

            if novo_titulo.strip():
                tags.delall("TIT2")
                tags.add(TIT2(encoding=3, text=novo_titulo.strip()))
            if novo_artista.strip():
                tags.delall("TPE1")
                tags.add(TPE1(encoding=3, text=novo_artista.strip()))
            if novo_genero.strip():
                tags.delall("TCON")
                tags.add(TCON(encoding=3, text=novo_genero.strip()))

            if nova_capa_path and os.path.exists(nova_capa_path):
                mime = (
                    "image/png"
                    if nova_capa_path.lower().endswith(".png")
                    else "image/jpeg"
                )
                with open(nova_capa_path, "rb") as img_f:
                    img_bytes = img_f.read()
                tags.delall("APIC")
                tags.add(
                    APIC(
                        encoding=3,
                        mime=mime,
                        type=3,
                        desc="Cover",
                        data=img_bytes,
                    )
                )

            tags.save(file_path, v2_version=3)
            return True, "Metadados atualizados com sucesso!"

        elif ext == ".m4a":
            audio = MP4(file_path)
            if audio.tags is None:
                audio.add_tags()
            if novo_titulo.strip():
                audio.tags["\xa9nam"] = [novo_titulo.strip()]
            if novo_artista.strip():
                audio.tags["\xa9ART"] = [novo_artista.strip()]
            if novo_genero.strip():
                audio.tags["\xa9gen"] = [novo_genero.strip()]
            if nova_capa_path and os.path.exists(nova_capa_path):
                from mutagen.mp4 import MP4Cover

                fmt = (
                    MP4Cover.FORMAT_PNG
                    if nova_capa_path.lower().endswith(".png")
                    else MP4Cover.FORMAT_JPEG
                )
                with open(nova_capa_path, "rb") as img_f:
                    audio.tags["covr"] = [MP4Cover(img_f.read(), imageformat=fmt)]
            audio.save()
            return True, "Metadados atualizados com sucesso!"

        return False, "Formato não suportado para edição."
    except Exception as e:
        return False, f"Erro ao salvar metadados: {e}"