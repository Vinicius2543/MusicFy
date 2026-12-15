import os
import re
import shutil
import subprocess
import tempfile
import threading

_whisper_models: dict = {}
_model_lock = threading.Lock()


def _formatar_timestamp_lrc(segundos: float) -> str:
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


def _eh_alucinacao_whisper(texto: str) -> bool:
    limpo = re.sub(r"[^\w\s]", "", texto.lower()).strip()
    padroes_proibidos = (
        "o que você está fazendo",
        "o que voce esta fazendo",
        "o que você está tentando fazer",
        "o que voce esta tentando fazer",
        "obrigado por assistir",
        "legendas pela comunidade",
        "inscreva se no canal",
        "música",
        "musica",
        "music",
    )
    return limpo in padroes_proibidos or any(p in limpo for p in padroes_proibidos[:6])


def gerar_lrc_com_whisper(
    audio_path: str,
    model_size: str = "small",
    status_callback=None,
) -> tuple[bool, str]:
    """
    Transcreve a música diretamente usando faster-whisper ('small' ou 'large-v3')
    com proteção anti-alucinação.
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

        if status_callback:
            status_callback("Preparando áudio...")

        temp_wav = _converter_para_wav_16k(audio_path)
        alvo_audio = temp_wav if temp_wav else audio_path

        if status_callback:
            status_callback(f"Transcrevendo letra ({model_size})...")

        segments, _ = model.transcribe(
            alvo_audio,
            beam_size=5,
            vad_filter=False,
            condition_on_previous_text=False,
            repetition_penalty=1.2,
            no_repeat_ngram_size=3,
            temperature=(0.0, 0.2, 0.4, 0.6),
            compression_ratio_threshold=2.2,
            no_speech_threshold=0.8,
        )

        linhas_lrc = []
        ultimo_texto = ""
        repeticoes = 0

        for seg in segments:
            texto = (seg.text or "").strip()
            if not texto or _eh_alucinacao_whisper(texto):
                continue

            if texto.lower() == ultimo_texto.lower():
                repeticoes += 1
                if repeticoes >= 2:
                    continue
            else:
                ultimo_texto = texto
                repeticoes = 0

            ts = _formatar_timestamp_lrc(seg.start)
            linhas_lrc.append(f"{ts} {texto}")

        if not linhas_lrc:
            return False, "Não foi possível reconhecer vocais claros nesta música."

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