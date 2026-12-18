# 🎵 MusicFy — Downloader & Biblioteca Musical

Aplicativo desktop moderno desenvolvido em **Python + Flet** para baixar músicas, álbuns e playlists do **Spotify** e **YouTube**, organizar sua biblioteca local e reproduzir faixas com letras sincronizadas geradas por Inteligência Artificial.

## ✨ Funcionalidades

- **Downloader Multi-Plataforma:** Suporte a links individuais, álbuns e playlists do Spotify e YouTube, com gerenciamento automático dos motores `ffmpeg.exe` e `yt-dlp.exe`.
- **Formatos & Qualidade:** Exportação em MP3 (até 320 kbps), M4A, FLAC ou WAV com embutimento automático de capa, artista e álbum.
- **Biblioteca & Player Integrado:** Mini-player persistente, fila inteligente, histórico bidirecional de reprodução (Avançar → Voltar → Avançar), modo aleatório (`S`), repetição (`R`), Sleep Timer, atalhos de teclado (`Espaço`, `F11`, `M`) e suporte a teclas de mídia do fone de ouvido.
- **Auto-Playlists por Gênero:** Classificação automática de faixas (via API + fallback local) e criação de playlists inteligentes.
- **Letras Sincronizadas (`.lrc`) & Whisper IA (+ Demucs):** Download automático de letras e transcrição offline com `faster-whisper` (`small` ou `large-v3`), opção de isolamento vocal com **Demucs**, sincronização palavra por palavra, filtro anti-alucinação e editor integrado de timestamps.
- **Auto-Updater via GitHub Releases:** Verificação automática de novas versões em segundo plano com popup de novidades e atualização em um clique (suporte a `.zip` para pasta `--onedir` e `.exe` único).
- **Exportação Rápida:** Exporte qualquer playlist numerada diretamente para pastas locais ou pendrives.
- **Resiliência de Diretórios:** Fallback seguro automático caso uma pasta da biblioteca seja apagada antes de alterar o diretório configurado.

## 🚀 Como Executar pelo Código-Fonte

1. Clone o repositório:
   ```bash
   git clone [https://github.com/Vinicius2543/MusicFy.git](https://github.com/Vinicius2543/MusicFy.git)
   cd MusicFy

2. Crie e ative um ambiente virtual:
   python -m venv .venv
   
   Windows (PowerShell)
   .venv\Scripts\Activate.ps1

4. Instale as dependências:
   pip install -r requirements.txt

5. Execute o aplicativo:
   python src/main.py

Ou Baixe direto o app!
## ⬇️ Download (Windows)

👉 **[Baixar MusicFy v1.1.0 (.zip)](https://github.com/Vinicius2543/MusicFy/releases/latest/download/MusicFy.v1.1.0.zip)**
