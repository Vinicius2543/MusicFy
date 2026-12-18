import os
import re
import shutil
import subprocess
import tempfile
import threading

_whisper_models: dict = {}
_model_lock = threading.Lock()


def _formatar_timestamp_lrc(segundos: float) -> str:
    segundos = max(0.0, float(segundos))
    mins = int(segundos // 60)
    secs = segundos % 60
    return f"[{mins:02d}:{secs:05.2f}]"


def _get_hf_cache_dir() -> str:
    hf_home = os.environ.get("HF_HOME")
    if hf_home:
        return os.path.join(hf_home, "hub")
    return os.path.join(os.path.expanduser("~"), ".cache", "huggingface", "hub")


def _tamanho_pasta_mb(pasta: str) -> float:
    total = 0
    for root, _, files in os.walk(pasta):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return round(total / (1024 * 1024), 1)


def listar_modelos_whisper_baixados() -> list[dict]:
    """Retorna os modelos do faster-whisper armazenados no cache local e seu tamanho."""
    hub_dir = _get_hf_cache_dir()
    encontrados = []
    if not os.path.isdir(hub_dir):
        return encontrados

    for nome_pasta in os.listdir(hub_dir):
        if "faster-whisper-" in nome_pasta.lower():
            caminho = os.path.join(hub_dir, nome_pasta)
            if os.path.isdir(caminho):
                modelo_id = nome_pasta.split("faster-whisper-")[-1]
                encontrados.append(
                    {
                        "model_size": modelo_id,
                        "folder_name": nome_pasta,
                        "path": caminho,
                        "size_mb": _tamanho_pasta_mb(caminho),
                    }
                )
    return encontrados


def excluir_modelo_whisper(model_size: str) -> tuple[bool, str]:
    """Remove o modelo do cache do disco e da memória para liberar espaço."""
    global _whisper_models
    with _model_lock:
        _whisper_models.pop(model_size, None)

    hub_dir = _get_hf_cache_dir()
    if not os.path.isdir(hub_dir):
        return False, "Nenhum cache de modelo encontrado."

    removido = False
    for nome_pasta in os.listdir(hub_dir):
        if f"faster-whisper-{model_size}".lower() in nome_pasta.lower():
            caminho = os.path.join(hub_dir, nome_pasta)
            try:
                shutil.rmtree(caminho)
                removido = True
            except Exception as e:
                return False, f"Erro ao excluir modelo '{model_size}': {e}"

    if removido:
        return True, f"Modelo '{model_size}' excluído do disco!"
    return False, f"Modelo '{model_size}' não estava baixado."


def _converter_para_wav_16k(audio_path: str) -> str | None:
    """Converte o áudio rapidamente para WAV 16kHz mono."""
    try:
        fd, temp_wav = tempfile.mkstemp(suffix=".wav", prefix="musicfy_16k_")
        os.close(fd)
        creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        cmd = [
            "ffmpeg",
            "-y",
            "-i",
            audio_path,
            "-ac",
            "1",
            "-ar",
            "16000",
            temp_wav,
        ]
        res = subprocess.run(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
        )
        if res.returncode == 0 and os.path.exists(temp_wav):
            return temp_wav
        if os.path.exists(temp_wav):
            os.remove(temp_wav)
    except Exception:
        pass
    return None


def _separar_vocais_demucs(audio_path: str, status_callback=None) -> tuple[str | None, str | None]:
    """
    Se o Demucs estiver instalado, separa apenas a faixa de voz (vocals.wav).
    Retorna (caminho_vocals, temp_dir_para_limpar). Se não estiver disponível, retorna (None, None).
    """
    if shutil.which("demucs") is None:
        return None, None

    temp_dir = tempfile.mkdtemp(prefix="musicfy_demucs_")
    try:
        if status_callback:
            status_callback("Isolando voz da batida (Demucs)...")

        creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        cmd = [
            "demucs",
            "--two-stems=vocals",
            "-n",
            "htdemucs",
            "-o",
            temp_dir,
            audio_path,
        ]
        res = subprocess.run(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
        )
        if res.returncode == 0:
            for root, _, files in os.walk(temp_dir):
                for f in files:
                    if f.lower() == "vocals.wav":
                        return os.path.join(root, f), temp_dir
    except Exception:
        pass

    shutil.rmtree(temp_dir, ignore_errors=True)
    return None, None


def _limpar_texto_linha(texto: str) -> str:
    # Remove anotações entre colchetes/parênteses como [Música], (risos)
    texto = re.sub(r"\[.*?\]|\(.*?\)", "", texto)
    texto = re.sub(r"\s+", " ", texto).strip()
    return texto


def _eh_alucinacao_whisper(texto: str) -> bool:
    limpo = re.sub(r"[^\w\s]", "", texto.lower()).strip()
    if not limpo:
        return True

    padroes_exatos = {
        "musica",
        "música",
        "music",
        "instrumental",
        "solo",
        "aplausos",
        "risos",
    }
    if limpo in padroes_exatos:
        return True

    padroes_contidos = (
        "o que você está fazendo",
        "o que voce esta fazendo",
        "o que você está tentando fazer",
        "o que voce esta tentando fazer",
        "obrigado por assistir",
        "obrigada por assistir",
        "legendas pela comunidade",
        "legendado por",
        "inscreva se no canal",
        "deixe seu like",
        "thanks for watching",
        "subtitles by",
    )
    return any(p in limpo for p in padroes_contidos)


def _dividir_segmento_em_linhas(seg, max_chars: int = 58, max_palavras: int = 10) -> list[tuple[float, str]]:
    """
    Usa word_timestamps quando disponíveis para quebrar frases longas
    em linhas curtas com o timestamp exato da primeira palavra de cada linha.
    """
    words = getattr(seg, "words", None)
    if not words:
        texto = _limpar_texto_linha(seg.text or "")
        return [(float(seg.start), texto)] if texto else []

    linhas: list[tuple[float, str]] = []
    buf_palavras: list[str] = []
    buf_inicio: float | None = None

    for w in words:
        token = (getattr(w, "word", "") or "").strip()
        if not token:
            continue
        if buf_inicio is None:
            buf_inicio = float(getattr(w, "start", seg.start))

        texto_candidato = " ".join(buf_palavras + [token])
        quebrou_tamanho = (
            len(buf_palavras) >= max_palavras or len(texto_candidato) > max_chars
        )
        terminou_pontuacao = token.endswith((".", "!", "?", ";"))

        if quebrou_tamanho and buf_palavras:
            linha_limpa = _limpar_texto_linha(" ".join(buf_palavras))
            if linha_limpa:
                linhas.append((buf_inicio, linha_limpa))
            buf_palavras = [token]
            buf_inicio = float(getattr(w, "start", seg.start))
        else:
            buf_palavras.append(token)
            if terminou_pontuacao and len(buf_palavras) >= 4:
                linha_limpa = _limpar_texto_linha(" ".join(buf_palavras))
                if linha_limpa:
                    linhas.append((buf_inicio, linha_limpa))
                buf_palavras = []
                buf_inicio = None

    if buf_palavras and buf_inicio is not None:
        linha_limpa = _limpar_texto_linha(" ".join(buf_palavras))
        if linha_limpa:
            linhas.append((buf_inicio, linha_limpa))

    return linhas


def gerar_lrc_com_whisper(
    audio_path: str,
    model_size: str = "small",
    status_callback=None,
    use_demucs: bool = False,
) -> tuple[bool, str]:
    """
    Transcreve a música usando faster-whisper ('small' ou 'large-v3')
    com separação vocal opcional (Demucs), word_timestamps e proteção anti-alucinação.
    """
    if not audio_path or not os.path.exists(audio_path):
        return False, "Arquivo de áudio não encontrado."

    try:
        from faster_whisper import WhisperModel
    except ImportError:
        return (
            False,
            "Biblioteca 'faster-whisper' não instalada. Rode: pip install faster-whisper",
        )

    temp_wav = None
    demucs_dir = None
    try:
        with _model_lock:
            if model_size not in _whisper_models:
                if status_callback:
                    status_callback(
                        f"Carregando modelo '{model_size}' (pode baixar na 1ª vez)..."
                    )
                _whisper_models[model_size] = WhisperModel(
                    model_size,
                    device="cpu",
                    compute_type="int8",
                )
            model = _whisper_models[model_size]

        # Tenta isolar a voz com Demucs apenas se o usuário ativou a opção
        vocals_path, demucs_dir = None, None
        if use_demucs:
            vocals_path, demucs_dir = _separar_vocais_demucs(
                audio_path, status_callback=status_callback
            )
        fonte_audio = vocals_path if vocals_path else audio_path

        if status_callback:
            status_callback("Preparando áudio (16kHz mono)...")

        temp_wav = _converter_para_wav_16k(fonte_audio)
        alvo_audio = temp_wav if temp_wav else fonte_audio

        if status_callback:
            status_callback(f"Transcrevendo e sincronizando letra ({model_size})...")

        segments, _ = model.transcribe(
            alvo_audio,
            beam_size=5,
            word_timestamps=True,
            vad_filter=True,
            vad_parameters={
                "min_silence_duration_ms": 400,
                "speech_pad_ms": 250,
            },
            condition_on_previous_text=False,
            repetition_penalty=1.15,
            no_repeat_ngram_size=3,
            temperature=(0.0, 0.2, 0.4),
            compression_ratio_threshold=2.2,
            no_speech_threshold=0.75,
        )

        entradas: list[tuple[float, str]] = []
        ultimo_texto = ""
        repeticoes = 0

        for seg in segments:
            for ts_seg, texto in _dividir_segmento_em_linhas(seg):
                if not texto or _eh_alucinacao_whisper(texto):
                    continue

                if texto.lower() == ultimo_texto.lower():
                    repeticoes += 1
                    if repeticoes >= 2:
                        continue
                else:
                    ultimo_texto = texto
                    repeticoes = 0

                entradas.append((ts_seg, texto))

        if not entradas:
            return False, "Não foi possível reconhecer vocais claros nesta música."

        entradas.sort(key=lambda x: x[0])
        linhas_lrc = [f"{_formatar_timestamp_lrc(ts)} {txt}" for ts, txt in entradas]

        lrc_path = os.path.splitext(audio_path)[0] + ".lrc"
        with open(lrc_path, "w", encoding="utf-8") as f:
            f.write("\n".join(linhas_lrc) + "\n")

        return True, lrc_path

    except Exception as e:
        return False, f"Erro ao gerar letra com Whisper: {e}"
    finally:
        if temp_wav and os.path.exists(temp_wav):
            try:
                os.remove(temp_wav)
            except OSError:
                pass
        if demucs_dir and os.path.isdir(demucs_dir):
            shutil.rmtree(demucs_dir, ignore_errors=True)