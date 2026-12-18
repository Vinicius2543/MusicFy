import threading


class SMTCService:
    """
    Integra o MusicFy ao SMTC (System Media Transport Controls) do Windows 10/11.
    Permite controlar o player pelos botões do fone Bluetooth/cabo e exibe a música
    no card de mídia do sistema.
    """

    def __init__(self, on_play=None, on_pause=None, on_next=None, on_prev=None):
        self._on_play = on_play
        self._on_pause = on_pause
        self._on_next = on_next
        self._on_prev = on_prev
        self._player = None
        self._smtc = None
        self._ativo = False

    def iniciar(self):
        if self._ativo:
            return
        try:
            from winsdk.windows.media import (
                MediaPlaybackStatus,
                MediaPlaybackType,
                SystemMediaTransportControlsButton,
            )
            from winsdk.windows.media.playback import MediaPlayer

            self._MediaPlaybackStatus = MediaPlaybackStatus
            self._MediaPlaybackType = MediaPlaybackType
            self._Button = SystemMediaTransportControlsButton

            self._player = MediaPlayer()
            self._player.command_manager.is_enabled = False

            self._smtc = self._player.system_media_transport_controls
            self._smtc.is_enabled = True
            self._smtc.is_play_enabled = True
            self._smtc.is_pause_enabled = True
            self._smtc.is_next_enabled = True
            self._smtc.is_previous_enabled = True
            self._smtc.playback_status = MediaPlaybackStatus.PAUSED

            self._smtc.add_button_pressed(self._ao_pressionar_botao)
            self._ativo = True
        except Exception as e:
            print(f"[SMTC] Não foi possível inicializar o controle de mídia: {e}")

    def _ao_pressionar_botao(self, sender, args):
        btn = args.button
        if btn == self._Button.PLAY and self._on_play:
            threading.Thread(target=self._on_play, daemon=True).start()
        elif btn == self._Button.PAUSE and self._on_pause:
            threading.Thread(target=self._on_pause, daemon=True).start()
        elif btn == self._Button.NEXT and self._on_next:
            threading.Thread(target=self._on_next, daemon=True).start()
        elif btn == self._Button.PREVIOUS and self._on_prev:
            threading.Thread(target=self._on_prev, daemon=True).start()

    def atualizar_musica(self, titulo: str, artista: str, tocando: bool = True):
        if not self._ativo or not self._smtc:
            return
        try:
            updater = self._smtc.display_updater
            updater.type = self._MediaPlaybackType.MUSIC
            updater.music_properties.title = titulo or "MusicFy"
            updater.music_properties.artist = artista or ""
            updater.update()

            self._smtc.playback_status = (
                self._MediaPlaybackStatus.PLAYING
                if tocando
                else self._MediaPlaybackStatus.PAUSED
            )
        except Exception:
            pass

    def atualizar_status(self, tocando: bool):
        if not self._ativo or not self._smtc:
            return
        try:
            self._smtc.playback_status = (
                self._MediaPlaybackStatus.PLAYING
                if tocando
                else self._MediaPlaybackStatus.PAUSED
            )
        except Exception:
            pass