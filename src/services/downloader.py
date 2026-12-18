import contextlib
import ctypes
import io
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime
from urllib.parse import parse_qs, urlparse
from utils.helpers import get_default_download_folder
from utils.library_scanner import (
    _classificar_fallback_local,
    consultar_genero_online,
    gravar_genero_no_arquivo,
)


def get_short_path_name(long_name):
    """Converte caminhos do Windows para o formato curto 8.3 para evitar erros de SSL com acentos."""
    try:
        buf_size = 260
        buf = ctypes.create_unicode_buffer(buf_size)
        get_short_path = ctypes.windll.kernel32.GetShortPathNameW
        if get_short_path(long_name, buf, buf_size):
            return buf.value
    except Exception:
        pass
    return long_name


def _get_app_dir() -> str:
    """Retorna a pasta raiz onde o MusicFy.exe (ou script) está sendo executado."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


def resolver_pasta_segura(caminho: str | None) -> str:
    """
    Garante que o diretório retornado existe.
    Se a pasta salva foi apagada ou é inválida, faz fallback seguro para a pasta padrão.
    """
    if caminho and os.path.isdir(caminho):
        return caminho
    padrao = get_default_download_folder()
    try:
        os.makedirs(padrao, exist_ok=True)
    except Exception:
        pass
    return padrao


def encontrar_ytdlp_externo() -> str | None:
    """Procura por um yt-dlp.exe portátil ao lado do MusicFy.exe."""
    candidatos = [
        os.path.join(_get_app_dir(), "yt-dlp.exe"),
        os.path.join(os.getcwd(), "yt-dlp.exe"),
    ]
    for path in candidatos:
        if os.path.isfile(path):
            return path
    return None


def atualizar_ytdlp_externo(log_fn=None) -> tuple[bool, str]:
    """
    Baixa/atualiza o yt-dlp.exe portátil diretamente do GitHub oficial.
    Permite manter downloads do YouTube funcionando a longo prazo sem recompilar o MusicFy.
    """
    url_oficial = (
        "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe"
    )
    destino = os.path.join(_get_app_dir(), "yt-dlp.exe")
    temp_path = destino + ".tmp"
    try:
        if log_fn:
            log_fn("[MOTOR] Verificando/baixando última versão do yt-dlp.exe...")
        req = urllib.request.Request(
            url_oficial, headers={"User-Agent": "MusicFy/1.1"}
        )
        with urllib.request.urlopen(req, timeout=45) as resp, open(
            temp_path, "wb"
        ) as out_file:
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                out_file.write(chunk)
        os.replace(temp_path, destino)
        if log_fn:
            log_fn(f"[MOTOR] yt-dlp.exe atualizado com sucesso em: {destino}")
        return True, destino
    except Exception as e:
        if os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except Exception:
                pass
        msg = f"Falha ao atualizar yt-dlp.exe: {e}"
        if log_fn:
            log_fn(f"[ERRO] {msg}")
        return False, msg


def encontrar_ffmpeg() -> str | None:
    """Procura pelo ffmpeg.exe na pasta do app ou no PATH do Windows."""
    candidatos = [
        os.path.join(_get_app_dir(), "ffmpeg.exe"),
        os.path.join(os.getcwd(), "ffmpeg.exe"),
    ]
    for path in candidatos:
        if os.path.isfile(path):
            return path
    return shutil.which("ffmpeg")


def baixar_ffmpeg_externo(log_fn=None) -> tuple[bool, str]:
    """
    Baixa o ffmpeg-release-essentials.zip oficial (gyan.dev), extrai apenas o ffmpeg.exe
    para a pasta do MusicFy.exe e apaga o arquivo temporário.
    """
    url_ffmpeg = (
        "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
    )
    destino_exe = os.path.join(_get_app_dir(), "ffmpeg.exe")
    temp_zip = None
    try:
        if log_fn:
            log_fn(
                "[MOTOR] FFmpeg não encontrado. Baixando ffmpeg.exe oficial (~90 MB)..."
            )
        fd, temp_zip = tempfile.mkstemp(suffix=".zip", prefix="musicfy_ffmpeg_")
        os.close(fd)

        req = urllib.request.Request(
            url_ffmpeg, headers={"User-Agent": "MusicFy/1.1"}
        )
        with urllib.request.urlopen(req, timeout=120) as resp, open(
            temp_zip, "wb"
        ) as out_file:
            while True:
                chunk = resp.read(131072)
                if not chunk:
                    break
                out_file.write(chunk)

        if log_fn:
            log_fn("[MOTOR] Extraindo apenas ffmpeg.exe...")

        encontrado = False
        with zipfile.ZipFile(temp_zip, "r") as zf:
            for member in zf.namelist():
                if member.lower().endswith("/bin/ffmpeg.exe"):
                    with zf.open(member) as src, open(
                        destino_exe, "wb"
                    ) as dst:
                        shutil.copyfileobj(src, dst)
                    encontrado = True
                    break

        if not encontrado:
            raise RuntimeError("bin/ffmpeg.exe não encontrado dentro do pacote ZIP.")

        if log_fn:
            log_fn(f"[MOTOR] ffmpeg.exe pronto em: {destino_exe}")
        return True, destino_exe
    except Exception as e:
        msg = f"Falha ao baixar FFmpeg: {e}"
        if log_fn:
            log_fn(f"[ERRO] {msg}")
        return False, msg
    finally:
        if temp_zip and os.path.exists(temp_zip):
            try:
                os.remove(temp_zip)
            except Exception:
                pass


def exportar_falhas_txt(falhas: list[dict], destino_pasta: str) -> str:
    """
    Exporta a lista de músicas que falharam ou não foram encontradas para um arquivo .txt.
    Retorna o caminho completo do arquivo gerado.
    """
    pasta = resolver_pasta_segura(destino_pasta)
    timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    caminho_txt = os.path.join(pasta, f"MusicFy_Falhas_{timestamp}.txt")

    linhas = [
        "=== MusicFy - Relatório de Falhas de Download ===",
        f"Data: {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}",
        f"Total de falhas: {len(falhas)}",
        "=" * 49,
        "",
    ]
    for i, item in enumerate(falhas, start=1):
        nome = str(item.get("nome", "Desconhecida")).strip()
        motivo = str(item.get("motivo", "Falha ao baixar")).strip()
        url_origem = str(item.get("url_origem", "")).strip()
        linhas.append(f"{i}. {nome}")
        linhas.append(f"   Motivo: {motivo}")
        if url_origem:
            linhas.append(f"   Link: {url_origem}")
        linhas.append("")

    with open(caminho_txt, "w", encoding="utf-8") as f:
        f.write("\n".join(linhas))

    return caminho_txt


def _registrar_app_id_windows():
    """Registra o AppUserModelID 'MusicFy.Downloader' no Windows para notificações com nome próprio."""
    if os.name != "nt":
        return
    try:
        import winreg

        key_path = r"Software\Classes\AppUserModelId\MusicFy.Downloader"
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, "MusicFy")
    except Exception:
        pass


def notificar_windows(titulo: str, mensagem: str):
    """Envia uma notificação nativa no Windows 10/11 exibindo o nome MusicFy."""
    if os.name != "nt":
        return
    try:
        _registrar_app_id_windows()
        from winotify import Notification, audio

        toast = Notification(
            app_id="MusicFy.Downloader",
            title=titulo,
            msg=mensagem,
            duration="short",
        )
        toast.set_audio(audio.Default, loop=False)
        toast.show()
    except Exception:
        pass


def buscar_e_salvar_lrc_lrclib(caminho_audio: str, log_fn=None):
    """Busca letra sincronizada (.lrc) na API gratuita do LRCLIB usando os metadados do arquivo."""
    try:
        from mutagen import File as MutagenFile

        lrc_path = os.path.splitext(caminho_audio)[0] + ".lrc"
        if os.path.exists(lrc_path):
            return

        audio = MutagenFile(caminho_audio, easy=True)
        titulo = ""
        artista = ""
        if audio and audio.tags:
            titulo = str(audio.tags.get("title", [""])[0]).strip()
            artista = str(audio.tags.get("artist", [""])[0]).strip()

        if not titulo:
            nome_base = os.path.splitext(os.path.basename(caminho_audio))[0]
            if " - " in nome_base:
                artista, titulo = nome_base.split(" - ", 1)
            else:
                titulo = nome_base

        query = urllib.parse.urlencode({"track_name": titulo, "artist_name": artista})
        url_api = f"https://lrclib.net/api/search?{query}"
        req = urllib.request.Request(url_api, headers={"User-Agent": "MusicFy/1.1"})

        with urllib.request.urlopen(req, timeout=8) as resp:
            resultados = json.loads(resp.read().decode("utf-8"))

        for item in resultados:
            synced = item.get("syncedLyrics")
            if synced:
                with open(lrc_path, "w", encoding="utf-8") as f:
                    f.write(synced)
                if log_fn:
                    log_fn(
                        f"[LETRA] Sincronizada (.lrc) salva: {os.path.basename(lrc_path)}"
                    )
                return
    except Exception:
        pass


def identificar_e_gravar_genero_arquivo(caminho_audio: str, log_fn=None):
    """Descobre o gênero oficial via iTunes API (com fallback local) e grava no arquivo."""
    try:
        from mutagen import File as MutagenFile

        audio = MutagenFile(caminho_audio, easy=True)
        titulo = ""
        artista = ""
        if audio and audio.tags:
            titulo = str(audio.tags.get("title", [""])[0]).strip()
            artista = str(audio.tags.get("artist", [""])[0]).strip()

        if not titulo:
            nome_base = os.path.splitext(os.path.basename(caminho_audio))[0]
            if " - " in nome_base:
                artista, titulo = nome_base.split(" - ", 1)
            else:
                titulo = nome_base

        genero_real = consultar_genero_online(titulo, artista)
        if not genero_real:
            genero_real = _classificar_fallback_local(titulo, artista)

        if genero_real and genero_real != "Outros":
            gravar_genero_no_arquivo(caminho_audio, genero_real)
            if log_fn:
                log_fn(
                    f"[GÊNERO] '{os.path.basename(caminho_audio)}' -> {genero_real}"
                )
    except Exception:
        pass


def _executar_modulo_empacotado(
    modulo: str, args: list[str], processar_linha_fn
) -> int:
    """
    Executa yt_dlp ou spotdl diretamente em memória quando rodando como .exe (PyInstaller),
    repassando cada linha de saída para o mesmo parser da fila sem abrir outra janela.
    """

    class _LineRouter(io.TextIOBase):
        def __init__(self):
            self._buf = ""

        def write(self, s):
            if not s:
                return 0
            self._buf += s
            while "\n" in self._buf or "\r" in self._buf:
                partes = re.split(r"[\r\n]+", self._buf, maxsplit=1)
                if len(partes) == 2:
                    linha, self._buf = partes
                    if linha.strip():
                        processar_linha_fn(linha)
                else:
                    break
            return len(s)

        def flush(self):
            if self._buf.strip():
                processar_linha_fn(self._buf)
                self._buf = ""

    router = _LineRouter()
    old_argv = sys.argv[:]
    orig_signal = signal.signal

    def _safe_signal(sig, handler):
        if threading.current_thread() is threading.main_thread():
            return orig_signal(sig, handler)
        return None

    signal.signal = _safe_signal
    try:
        with contextlib.redirect_stdout(router), contextlib.redirect_stderr(router):
            if modulo == "spotdl":
                from spotdl.console.entry_point import console_entry_point
                from spotdl.utils.spotify import SpotifyClient

                SpotifyClient._instance = None
                sys.argv = ["spotdl"] + args
                console_entry_point()
                router.flush()
                return 0
            elif modulo == "yt_dlp":
                import yt_dlp

                yt_dlp.main(args)
                router.flush()
                return 0
    except SystemExit as e:
        router.flush()
        return int(e.code) if isinstance(e.code, int) else 0
    except Exception as e:
        router.flush()
        processar_linha_fn(f"ERROR: Falha interna ({modulo}): {e}")
        return 1
    finally:
        signal.signal = orig_signal
        sys.argv = old_argv
    return 1


class DownloadService:

    def __init__(self, output_path: str = None):
        self.output_path = resolver_pasta_segura(output_path)
        self.is_running = False
        self.processo = None
        self._cancelado = False

    def cancel_download(self):
        if self.is_running:
            self._cancelado = True
            if self.processo:
                try:
                    self.processo.terminate()
                except Exception:
                    pass

    def _eh_url_youtube(self, url: str) -> bool:
        u = url.lower()
        return "youtube.com" in u or "youtu.be" in u or "music.youtube.com" in u

    def _analisar_url_youtube(self, url: str) -> tuple[str, bool]:
        parsed = urlparse(url)
        query = parse_qs(parsed.query)
        if "/playlist" in parsed.path and "list" in query:
            return url, True
        if "list" in query:
            return url, True
        return url, False

    def _executar_fila(
        self,
        urls: list[str],
        output_dir: str,
        audio_format: str = "mp3",
        bitrate: str = "320k",
        use_playlist_subfolder: bool = True,
        generate_lrc: bool = False,
        normalize_audio: bool = False,
        log_callback=None,
        progress_callback=None,
        queue_item_callback=None,
        on_complete=None,
    ):
        self.is_running = True
        self._cancelado = False
        sucesso_geral = True
        total_urls = len(urls)

        relatorio = {
            "baixadas": 0,
            "puladas": 0,
            "falhas": [],
            "cancelado": False,
        }

        def log(mensagem: str):
            if log_callback and callable(log_callback):
                try:
                    log_callback(mensagem)
                except Exception:
                    pass

        def reportar_progresso(atual: int, total: int, status_texto: str = ""):
            if progress_callback and callable(progress_callback):
                try:
                    progress_callback(atual, total, status_texto)
                except Exception:
                    pass

        def atualizar_item_fila(indice: int, estado: str):
            if queue_item_callback and callable(queue_item_callback):
                try:
                    queue_item_callback(indice, estado)
                except Exception:
                    pass

        try:
            destino_bruto = output_dir or self.output_path
            destino = resolver_pasta_segura(destino_bruto)
            if destino != destino_bruto and destino_bruto:
                log(
                    f"[AVISO] A pasta configurada não foi encontrada ({destino_bruto}). "
                    f"Usando pasta padrão: {destino}"
                )
            self.output_path = destino
            os.makedirs(destino, exist_ok=True)

            # Garante FFmpeg disponível (baixa automaticamente na 1ª vez se faltar)
            if not encontrar_ffmpeg():
                reportar_progresso(0, 0, "Baixando FFmpeg (primeira vez)...")
                ok_ff, _ = baixar_ffmpeg_externo(log)
                if not ok_ff:
                    log(
                        "[ERRO] Não foi possível baixar o FFmpeg automaticamente. "
                        "Verifique sua conexão ou coloque ffmpeg.exe na pasta do app."
                    )

            archive_file = os.path.join(destino, ".spotdl_historico.txt")
            python_executable = sys.executable
            ytdlp_externo = encontrar_ytdlp_externo()

            arquivos_antes = set()
            for r, _, fs in os.walk(destino):
                for fn in fs:
                    if fn.lower().endswith((".mp3", ".m4a")):
                        arquivos_antes.add(os.path.join(r, fn))

            env = os.environ.copy()
            env["PYTHONIOENCODING"] = "utf-8"
            env["PYTHONUTF8"] = "1"

            try:
                import certifi

                short_cert_path = get_short_path_name(certifi.where())
                env["CURL_CA_BUNDLE"] = short_cert_path
                env["SSL_CERT_FILE"] = short_cert_path
                env["REQUESTS_CA_BUNDLE"] = short_cert_path
                os.environ["CURL_CA_BUNDLE"] = short_cert_path
                os.environ["SSL_CERT_FILE"] = short_cert_path
                os.environ["REQUESTS_CA_BUNDLE"] = short_cert_path
            except Exception:
                pass

            formato = audio_format.lower() if audio_format in ("mp3", "m4a") else "mp3"
            creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            regex_total = re.compile(r"Found\s+(\d+)\s+song", re.IGNORECASE)

            ffmpeg_args = "ffmpeg:-ar 44100"
            if normalize_audio:
                ffmpeg_args = "ffmpeg:-ar 44100 -af loudnorm=I=-14:TP=-1:LRA=11"

            for idx, target_url in enumerate(urls):
                if self._cancelado:
                    atualizar_item_fila(idx, "cancelado")
                    continue

                atualizar_item_fila(idx, "baixando")
                prefixo_fila = f"[{idx + 1}/{total_urls}] " if total_urls > 1 else ""
                log(f"\n[FILA] {prefixo_fila}Processando: {target_url}")
                reportar_progresso(0, 0, f"{prefixo_fila}Consultando metadados...")

                id_match = re.search(
                    r"(?:track/|watch\?v=|youtu\.be/)([A-Za-z0-9_-]{11,22})",
                    target_url,
                )
                if id_match and os.path.exists(archive_file):
                    mid = id_match.group(1)
                    try:
                        with open(
                            archive_file, "r", encoding="utf-8", errors="ignore"
                        ) as af:
                            historico_txt = af.read()
                        if mid in historico_txt:
                            relatorio["puladas"] += 1
                            log(f"[PULADA] Faixa já consta no histórico local ({mid}).")
                            reportar_progresso(
                                1, 1, f"{prefixo_fila}Já baixada (pulada)."
                            )
                            atualizar_item_fila(idx, "concluido")
                            continue
                    except Exception:
                        pass

                eh_yt = self._eh_url_youtube(target_url)

                if eh_yt:
                    url_yt_final, eh_playlist_yt = self._analisar_url_youtube(target_url)
                    yt_template = os.path.join(
                        destino,
                        "%(playlist_title)s"
                        if (use_playlist_subfolder and eh_playlist_yt)
                        else "",
                        "%(title)s.%(ext)s",
                    )
                    modulo_nome = "yt_dlp"
                    modulo_args = [
                        url_yt_final,
                        "--js-runtimes",
                        "deno",
                        "--js-runtimes",
                        "node",
                        "--retries",
                        "5",
                        "--fragment-retries",
                        "5",
                        "-x",
                        "--audio-format",
                        formato,
                        "--audio-quality",
                        bitrate,
                        "--postprocessor-args",
                        ffmpeg_args,
                        "--embed-thumbnail",
                        "--add-metadata",
                        "--download-archive",
                        archive_file,
                        "-o",
                        yt_template,
                    ]
                    if not eh_playlist_yt:
                        modulo_args.append("--no-playlist")
                else:
                    is_playlist_ou_album = (
                        "playlist" in target_url.lower()
                        or "album" in target_url.lower()
                    )
                    if use_playlist_subfolder and is_playlist_ou_album:
                        output_template = os.path.join(
                            destino, "{list-name}", "{artist} - {title}.{output-ext}"
                        )
                    else:
                        output_template = os.path.join(
                            destino, "{artist} - {title}.{output-ext}"
                        )

                    modulo_nome = "spotdl"
                    modulo_args = [
                        "download",
                        target_url,
                        "--output",
                        output_template,
                        "--archive",
                        archive_file,
                        "--overwrite",
                        "skip",
                        "--threads",
                        "12",
                        "--format",
                        formato,
                        "--bitrate",
                        bitrate,
                        "--simple-tui",
                        "--audio",
                        "youtube-music",
                        "youtube",
                        "--yt-dlp-args",
                        "--retries 5 --fragment-retries 5",
                    ]
                    if normalize_audio:
                        modulo_args.extend(
                            ["--ffmpeg-args", "-af loudnorm=I=-14:TP=-1:LRA=11"]
                        )
                    if generate_lrc:
                        modulo_args.extend(
                            [
                                "--generate-lrc",
                                "--lyrics",
                                "synced",
                                "musixmatch",
                                "genius",
                            ]
                        )

                total_faixas = 0
                concluidas = 0
                falhas_neste_item = 0
                ultima_musica_buscada = ""

                def _processar_linha_saida(linha: str):
                    nonlocal total_faixas, concluidas, falhas_neste_item, ultima_musica_buscada
                    texto = linha.strip()
                    if not texto:
                        return

                    if (
                        "No supported JavaScript runtime" in texto
                        or "yt-dlp/wiki/EJS" in texto
                    ):
                        return

                    # Captura "Artista - Música" antes da falha
                    if ": Searching for song" in texto:
                        ultima_musica_buscada = texto.split(": Searching for song")[0].strip()

                    log(texto)

                    match_total = regex_total.search(texto)
                    if match_total:
                        total_faixas = int(match_total.group(1))
                        reportar_progresso(
                            concluidas,
                            total_faixas,
                            f"{prefixo_fila}Encontradas {total_faixas} faixas...",
                        )

                    texto_lower = texto.lower()

                    if (
                        texto_lower.startswith("downloaded ")
                        or "[extractaudio]" in texto_lower
                    ):
                        relatorio["baixadas"] += 1
                        if total_faixas == 0:
                            total_faixas = 1
                        concluidas = min(concluidas + 1, total_faixas)
                        reportar_progresso(
                            concluidas,
                            total_faixas,
                            f"{prefixo_fila}Processando: {concluidas} de {total_faixas}",
                        )

                    elif (
                        texto_lower.startswith("skipping ")
                        or "already exists" in texto_lower
                        or "already in archive" in texto_lower
                        or "has already been recorded in the archive" in texto_lower
                    ):
                        relatorio["puladas"] += 1
                        if total_faixas == 0:
                            total_faixas = 1
                        concluidas = min(concluidas + 1, total_faixas)
                        reportar_progresso(
                            concluidas,
                            total_faixas,
                            f"{prefixo_fila}Processando: {concluidas} de {total_faixas}",
                        )

                    elif (
                        "audioprovidererror" in texto_lower
                        or "lookuperror" in texto_lower
                        or texto_lower.startswith("error:")
                    ):
                        falhas_neste_item += 1
                        motivo_limpo = "Falha ao buscar/baixar áudio"
                        if "audioprovidererror" in texto_lower:
                            motivo_limpo = "AudioProviderError (YouTube/YT-DLP)"
                        elif "lookuperror" in texto_lower:
                            motivo_limpo = "Não encontrada no YouTube"

                        # Extrai o ID do YouTube se existir na mensagem de erro
                        id_yt_match = re.search(r"\[youtube\]\s+([A-Za-z0-9_-]{11})", texto)
                        link_yt_direto = (
                            f"https://www.youtube.com/watch?v={id_yt_match.group(1)}"
                            if id_yt_match
                            else target_url
                        )
                        nome_falha = ultima_musica_buscada if ultima_musica_buscada else texto

                        relatorio["falhas"].append(
                            {
                                "nome": nome_falha,
                                "motivo": motivo_limpo,
                                "url_origem": link_yt_direto,
                            }
                        )
                        if total_faixas == 0:
                            total_faixas = 1
                        concluidas = min(concluidas + 1, total_faixas)
                        reportar_progresso(
                            concluidas,
                            total_faixas,
                            f"{prefixo_fila}Processando: {concluidas} de {total_faixas}",
                        )

                if modulo_nome == "yt_dlp" and ytdlp_externo:
                    comando = [ytdlp_externo] + modulo_args
                    self.processo = subprocess.Popen(
                        comando,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        bufsize=1,
                        env=env,
                        creationflags=creationflags,
                    )
                    if self.processo.stdout:
                        for linha in iter(self.processo.stdout.readline, ""):
                            _processar_linha_saida(linha)
                        self.processo.stdout.close()
                    self.processo.wait()
                    return_code = self.processo.returncode
                elif getattr(sys, "frozen", False):
                    return_code = _executar_modulo_empacotado(
                        modulo_nome, modulo_args, _processar_linha_saida
                    )
                else:
                    comando = [python_executable, "-u", "-m", modulo_nome] + modulo_args
                    self.processo = subprocess.Popen(
                        comando,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        bufsize=1,
                        env=env,
                        creationflags=creationflags,
                    )

                    if self.processo.stdout:
                        for linha in iter(self.processo.stdout.readline, ""):
                            _processar_linha_saida(linha)
                        self.processo.stdout.close()

                    self.processo.wait()
                    return_code = self.processo.returncode

                if self._cancelado:
                    atualizar_item_fila(idx, "cancelado")
                    relatorio["cancelado"] = True
                    sucesso_geral = False
                    break
                elif return_code == 0 and falhas_neste_item == 0:
                    if concluidas == 0:
                        relatorio["puladas"] += 1
                        log("[PULADA] Faixa(s) já existente(s) na pasta de destino.")
                        if id_match:
                            try:
                                with open(archive_file, "a", encoding="utf-8") as af:
                                    af.write(f"{id_match.group(1)}\n")
                            except Exception:
                                pass
                    atualizar_item_fila(idx, "concluido")
                elif return_code == 0 and falhas_neste_item > 0:
                    atualizar_item_fila(idx, "erro")
                    sucesso_geral = False
                else:
                    atualizar_item_fila(idx, "erro")
                    sucesso_geral = False
                    if falhas_neste_item == 0:
                        relatorio["falhas"].append(
                            {
                                "nome": target_url,
                                "motivo": f"Erro de execução (código {return_code})",
                                "url_origem": target_url,
                            }
                        )

            if not self._cancelado:
                for r, _, fs in os.walk(destino):
                    for fn in fs:
                        if fn.lower().endswith((".mp3", ".m4a")):
                            caminho_completo = os.path.join(r, fn)
                            if caminho_completo not in arquivos_antes:
                                identificar_e_gravar_genero_arquivo(
                                    caminho_completo, log
                                )
                                if generate_lrc:
                                    buscar_e_salvar_lrc_lrclib(caminho_completo, log)

            if self._cancelado:
                log("[AVISO] Fila cancelada pelo usuário.")
                reportar_progresso(0, 0, "Cancelado pelo usuário.")
            else:
                status_final = (
                    f"Concluído! {relatorio['baixadas']} baixada(s), "
                    f"{relatorio['puladas']} pulada(s), "
                    f"{len(relatorio['falhas'])} falha(s)"
                )
                reportar_progresso(1, 1, status_final)
                log(f"\n[SISTEMA] {status_final}")
                notificar_windows(
                    "Processamento Concluído",
                    f"Baixadas: {relatorio['baixadas']} | Puladas: {relatorio['puladas']} | Falhas: {len(relatorio['falhas'])}",
                )

        except Exception as e:
            sucesso_geral = False
            log(f"[ERRO] Falha crítica na fila de download: {e}")
        finally:
            self.is_running = False
            self.processo = None
            if on_complete and callable(on_complete):
                try:
                    on_complete(sucesso_geral, relatorio)
                except Exception:
                    pass

    def start_queue(
        self,
        urls: list[str],
        output_path: str = None,
        audio_format: str = "mp3",
        bitrate: str = "320k",
        use_playlist_subfolder: bool = True,
        generate_lrc: bool = False,
        normalize_audio: bool = False,
        log_callback=None,
        progress_callback=None,
        queue_item_callback=None,
        on_complete=None,
    ):
        if self.is_running:
            if log_callback:
                log_callback("[AVISO] Já existe um download em andamento.")
            return

        if not urls:
            if log_callback:
                log_callback("[ERRO] Adicione pelo menos um link à fila.")
            return

        thread = threading.Thread(
            target=self._executar_fila,
            args=(
                urls,
                output_path,
                audio_format,
                bitrate,
                use_playlist_subfolder,
                generate_lrc,
                normalize_audio,
                log_callback,
                progress_callback,
                queue_item_callback,
                on_complete,
            ),
            daemon=True,
        )
        thread.start()