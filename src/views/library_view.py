import os
import random
import re
import shutil
import subprocess
import time
import flet as ft
import flet_audio as fta
from services.whisper_service import (
    excluir_modelo_whisper,
    gerar_lrc_com_whisper,
    listar_modelos_whisper_baixados,
)
from utils.config_manager import load_config, save_config
from utils.library_scanner import (
    atualizar_metadados_arquivo,
    enriquecer_generos_biblioteca,
    get_track_cover,
    parse_lrc_file,
    scan_music_library,
)
from utils.playlist_manager import (
    add_track_to_playlist,
    create_playlist,
    delete_playlist,
    generate_genre_playlists,
    load_playlists,
    move_track_in_playlist,
    remove_deleted_track_everywhere,
    remove_track_from_playlist,
    set_playlist_tracks,
)
from services.downloader import notificar_windows

SPOTIFY_GREEN = "#1DB954"


class LibraryView:

    def __init__(
        self,
        page: ft.Page,
        audio_player: fta.Audio,
        folder_picker: ft.FilePicker,
        config: dict,
        themes: dict,
        get_theme_fn,
        get_output_path_fn,
        smtc_service=None,
    ):
        self.page = page
        self.audio_player = audio_player
        self.folder_picker = folder_picker
        self.config = config
        self.themes = themes
        self._get_theme = get_theme_fn
        self._get_output_path = get_output_path_fn
        self.smtc = smtc_service

        self.all_tracks: list[dict] = []
        self.visible_tracks: list[dict] = []
        self.playlists: dict = load_playlists()
        self.selected_filter: str = "ALL"

        # Controle de foco / modais (bloqueia atalhos globais enquanto digita)
        self._modal_open = False

        # Estado persistido do Player
        self.current_playing_track: dict | None = None
        self.is_playing = False
        self._track_completed = False
        self.current_duration_ms = 0
        self.current_position_ms = int(self.config.get("last_track_pos_ms", 0))
        self.pending_seek_ms = int(self.config.get("last_track_pos_ms", 0))
        self.repeat_mode = self.config.get("repeat_mode", "off")
        self.shuffle_enabled = bool(self.config.get("shuffle_enabled", False))
        self._play_history: list[str] = []
        self._forward_history: list[str] = []
        self.volume_level = float(self.config.get("player_volume", 1.0))
        self.is_muted = self.volume_level == 0
        self._is_seeking = False
        self._last_ui_tick = 0.0
        self._last_pos_save_tick = 0.0
        self._session_restored = False

        # Dimensões dos sliders customizados sem foco
        self._progress_bar_width = 360.0
        self._progress_pct = 0.0
        self._volume_bar_width = 100.0

        # Sleep Timer
        self.sleep_deadline: float | None = None
        self.sleep_stop_after_track: bool = False

        # Letras Sincronizadas (.lrc) & Whisper
        self.lyrics_visible = False
        self.current_lyrics: list[tuple[int, str]] = []
        self.active_lyric_idx = -1
        self.is_generating_whisper = False
        self.whisper_status_msg = ""

        # Eventos do player e teclado global
        self.audio_player.volume = self.volume_level
        self.audio_player.on_duration_change = self._on_audio_duration_change
        self.audio_player.on_position_change = self._on_audio_position_change
        self.audio_player.on_state_change = self._on_audio_state_change
        self.page.on_keyboard_event = self._on_keyboard_shortcut

    def _sem_foco(
        self,
        widget: ft.Container,
        on_click,
        tooltip: str | None = None,
        disabled: bool = False,
    ):
        """Envolve o widget em GestureDetector para não entrar no ciclo de foco do teclado."""
        if tooltip:
            widget.tooltip = tooltip
        return ft.GestureDetector(
            mouse_cursor=ft.MouseCursor.BASIC if disabled else ft.MouseCursor.CLICK,
            on_tap=None if disabled else on_click,
            content=widget,
        )

    def _make_pill_button(
        self,
        label: str,
        icon,
        bgcolor: str,
        color: str,
        on_click,
        tooltip: str | None = None,
        visible: bool = True,
    ):
        """Cria um botão arredondado usando Container + GestureDetector (0% foco de teclado)."""
        ico = ft.Icon(icon, color=color, size=16)
        txt = ft.Text(label, color=color, size=13, weight=ft.FontWeight.BOLD)
        box = ft.Container(
            bgcolor=bgcolor,
            padding=ft.Padding.symmetric(horizontal=16, vertical=9),
            border_radius=20,
            content=ft.Row(
                controls=[ico, txt],
                spacing=6,
                tight=True,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )
        gd = self._sem_foco(box, on_click=on_click, tooltip=tooltip)
        gd.visible = visible
        return gd, box, ico, txt

    def _set_player_controls_disabled(self, disabled: bool):
        for gd, handler in (
            (self.btn_play_pause, self._on_play_pause_click),
            (self.btn_prev_track, self._on_prev_track_click),
            (self.btn_next_track, self._on_next_track_click),
        ):
            gd.on_tap = None if disabled else handler
            gd.mouse_cursor = ft.MouseCursor.BASIC if disabled else ft.MouseCursor.CLICK
            gd.content.opacity = 0.45 if disabled else 1.0

    def _open_modal(self, dialog: ft.AlertDialog):
        self._modal_open = True
        dialog.on_dismiss = lambda _: setattr(self, "_modal_open", False)
        self.page.show_dialog(dialog)

    def _close_modal(self):
        self._modal_open = False
        self.page.pop_dialog()

    # ================= SLIDERS CUSTOMIZADOS (SEM FOCO) =================
    def _update_progress_visual(self, pct: float):
        self._progress_pct = max(0.0, min(100.0, float(pct)))
        w = max(0.0, min(self._progress_bar_width, (self._progress_pct / 100.0) * self._progress_bar_width))
        self.progress_fill.width = w
        self.progress_thumb.left = max(0.0, min(self._progress_bar_width - 12.0, w - 6.0))

    def _update_volume_visual(self, level: float):
        lvl = max(0.0, min(1.0, float(level)))
        w = lvl * self._volume_bar_width
        self.volume_fill.width = w
        self.volume_thumb.left = max(0.0, min(self._volume_bar_width - 12.0, w - 6.0))

    def _calc_progress_pct_from_event(self, e) -> float:
        x = getattr(e, "local_x", None)
        if x is None:
            pos = getattr(e, "local_position", None)
            x = getattr(pos, "x", 0.0) if pos else 0.0
        return max(0.0, min(100.0, (float(x) / self._progress_bar_width) * 100.0))

    def _on_progress_tap(self, e):
        if not self.current_playing_track or self.current_duration_ms <= 0:
            return
        pct = self._calc_progress_pct_from_event(e)
        self._update_progress_visual(pct)
        self.page.run_task(self._seek_to_pct, pct)

    def _on_progress_drag_start(self, e):
        self._is_seeking = True

    def _on_progress_drag_update(self, e):
        if not self.current_playing_track or self.current_duration_ms <= 0:
            return
        pct = self._calc_progress_pct_from_event(e)
        self._update_progress_visual(pct)
        pos_ms = int((pct / 100.0) * self.current_duration_ms)
        cur_s = pos_ms // 1000
        tot_s = self.current_duration_ms // 1000
        self.player_time_text.value = (
            f"{cur_s // 60:02d}:{cur_s % 60:02d} / {tot_s // 60:02d}:{tot_s % 60:02d}"
        )
        self.progress_bar_stack.update()
        self.player_time_text.update()

    def _on_progress_drag_end(self, e):
        self._is_seeking = False
        if not self.current_playing_track or self.current_duration_ms <= 0:
            return
        self.page.run_task(self._seek_to_pct, self._progress_pct)

    async def _seek_to_pct(self, pct: float):
        try:
            if self.current_duration_ms > 0:
                pos_ms = int((pct / 100.0) * self.current_duration_ms)
                self.current_position_ms = pos_ms
                self.pending_seek_ms = pos_ms if not self.is_playing else 0
                self._last_ui_tick = 0.0

                cur_s = pos_ms // 1000
                tot_s = self.current_duration_ms // 1000
                self.player_time_text.value = (
                    f"{cur_s // 60:02d}:{cur_s % 60:02d} / {tot_s // 60:02d}:{tot_s % 60:02d}"
                )
                save_config({"last_track_pos_ms": pos_ms})

                if self.is_playing:
                    await self.audio_player.seek(ft.Duration(milliseconds=pos_ms))

                self.page.update()
        except RuntimeError:
            pass

    def _calc_volume_from_event(self, e) -> float:
        x = getattr(e, "local_x", None)
        if x is None:
            pos = getattr(e, "local_position", None)
            x = getattr(pos, "x", 0.0) if pos else 0.0
        return round(max(0.0, min(1.0, float(x) / self._volume_bar_width)), 2)

    def _apply_volume_from_event(self, e):
        self.volume_level = self._calc_volume_from_event(e)
        self.is_muted = self.volume_level == 0
        self.audio_player.volume = self.volume_level
        self.icon_mute.icon = (
            ft.Icons.VOLUME_OFF_ROUNDED if self.is_muted else ft.Icons.VOLUME_UP_ROUNDED
        )
        self._update_volume_visual(self.volume_level)
        save_config({"player_volume": self.volume_level})
        self.page.update()

    # ================= BUILD =================
    def build(self) -> ft.Column:
        t = self.themes[self._get_theme()]

        self.search_input = ft.TextField(
            label="Buscar na biblioteca",
            hint_text="Nome da música, artista, gênero ou pasta...",
            prefix_icon=ft.Icons.SEARCH_ROUNDED,
            filled=True,
            fill_color=t["input"],
            border_color=ft.Colors.TRANSPARENT,
            focused_border_color=SPOTIFY_GREEN,
            border_radius=10,
            autofocus=False,
            on_change=self._on_search_library,
            expand=True,
        )

        # Botões do topo 100% sem foco de teclado (GestureDetector)
        (
            self.btn_manage_playlist_tracks,
            self._box_manage_pl,
            self._ico_manage_pl,
            self._txt_manage_pl,
        ) = self._make_pill_button(
            "Adicionar Músicas",
            ft.Icons.ADD_ROUNDED,
            SPOTIFY_GREEN,
            "#000000",
            self._on_open_bulk_add_dialog,
            visible=False,
        )

        (
            self.btn_auto_genre,
            self._box_auto_genre,
            self._ico_auto_genre,
            self._txt_auto_genre,
        ) = self._make_pill_button(
            "Auto-Playlists por Gênero",
            ft.Icons.AUTO_AWESOME_ROUNDED,
            SPOTIFY_GREEN,
            "#000000",
            self._on_auto_generate_genres,
        )

        (
            self.btn_new_playlist,
            self._box_new_playlist,
            self._ico_new_playlist,
            self._txt_new_playlist,
        ) = self._make_pill_button(
            "Nova Playlist",
            ft.Icons.PLAYLIST_ADD_ROUNDED,
            t["nav_inactive"],
            t["text_primary"],
            self._on_open_new_playlist_dialog,
        )

        (
            self.btn_export_playlist,
            self._box_export_playlist,
            self._ico_export_playlist,
            self._txt_export_playlist,
        ) = self._make_pill_button(
            "Exportar Pasta",
            ft.Icons.DRIVE_FILE_MOVE_ROUNDED,
            t["nav_inactive"],
            t["text_primary"],
            self._on_export_current_view,
            tooltip="Copiar músicas desta visualização/playlist numeradas para uma pasta ou pendrive",
        )

        self.library_count_text = ft.Text(
            "0 músicas", size=12, color=t["text_muted"], weight=ft.FontWeight.W_600
        )

        self.icon_refresh_library = ft.Icon(
            ft.Icons.REFRESH_ROUNDED, color=SPOTIFY_GREEN, size=22
        )
        self.btn_refresh_library = self._sem_foco(
            ft.Container(content=self.icon_refresh_library, padding=8, border_radius=20),
            on_click=lambda _: self.refresh_library(force=True),
            tooltip="Atualizar músicas da pasta",
        )

        # ListView horizontal com padding inferior para a scrollbar ficar abaixo dos chips
        self.playlist_chips_row = ft.ListView(
            horizontal=True,
            spacing=8,
            height=50,
            padding=ft.Padding.only(bottom=14),
        )

        self.tracks_list_view = ft.ListView(
            spacing=6,
            expand=True,
            item_extent=64,
        )

        self.btn_edit_current_lrc = self._sem_foco(
            ft.Container(
                content=ft.Icon(
                    ft.Icons.EDIT_NOTE_ROUNDED, size=18, color=SPOTIFY_GREEN
                ),
                padding=6,
                border_radius=16,
            ),
            on_click=lambda _: self._open_edit_lrc_dialog(self.current_playing_track),
            tooltip="Editar letra (.lrc)",
        )
        self.btn_edit_current_lrc.visible = False

        self.btn_delete_current_lrc = self._sem_foco(
            ft.Container(
                content=ft.Icon(
                    ft.Icons.DELETE_OUTLINE_ROUNDED, size=17, color=ft.Colors.RED_400
                ),
                padding=6,
                border_radius=16,
            ),
            on_click=lambda _: self._confirm_delete_lrc(self.current_playing_track),
            tooltip="Excluir letra (.lrc)",
        )
        self.btn_delete_current_lrc.visible = False

        self.btn_delete_current_lrc = self._sem_foco(
            ft.Container(
                content=ft.Icon(
                    ft.Icons.DELETE_OUTLINE_ROUNDED, size=17, color=ft.Colors.RED_400
                ),
                padding=6,
                border_radius=16,
                visible=False,
            ),
            on_click=lambda _: self._confirm_delete_lrc(self.current_playing_track),
            tooltip="Excluir letra (.lrc)",
        )

        self.lyrics_list_view = ft.ListView(
            spacing=8,
            scroll=ft.ScrollMode.AUTO,
            expand=True,
        )
        self.btn_edit_current_lrc = ft.IconButton(
            icon=ft.Icons.EDIT_NOTE_ROUNDED,
            icon_size=18,
            icon_color=SPOTIFY_GREEN,
            tooltip="Editar letra (.lrc)",
            visible=False,
            on_click=lambda _: self._open_edit_lrc_dialog(self.current_playing_track),
        )

        self.btn_delete_current_lrc = ft.IconButton(
            icon=ft.Icons.DELETE_OUTLINE_ROUNDED,
            icon_size=17,
            icon_color=ft.Colors.RED_400,
            tooltip="Excluir letra (.lrc)",
            visible=False,
            on_click=lambda _: self._confirm_delete_lrc(self.current_playing_track),
        )

        self.lyrics_list_view = ft.Column(
            spacing=8,
            scroll=ft.ScrollMode.AUTO,
            expand=True,
        )

        self.lyrics_panel = ft.Container(
            bgcolor=t["chip_bg"],
            padding=14,
            border_radius=12,
            width=330,
            visible=False,
            content=ft.Column(
                controls=[
                    ft.Row(
                        controls=[
                            ft.Icon(ft.Icons.LYRICS_ROUNDED, color=SPOTIFY_GREEN, size=18),
                            ft.Text("Letra Sincronizada", size=13, weight=ft.FontWeight.BOLD),
                            ft.Container(expand=True),
                            self.btn_edit_current_lrc,
                            self.btn_delete_current_lrc,
                            ft.IconButton(
                                icon=ft.Icons.CLOSE_ROUNDED,
                                icon_size=16,
                                tooltip="Fechar letra",
                                on_click=self._toggle_lyrics_panel,
                            ),
                        ],
                        spacing=2,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    ft.Divider(height=1, color=t["terminal_border"]),
                    self.lyrics_list_view,
                ],
                spacing=8,
                expand=True,
            ),
        )

        # ================= MINI PLAYER =================
        self._empty_pixel = (
            "data:image/png;base64,"
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
        )
        self.player_cover_img = ft.Image(
            src=self._empty_pixel,
            width=48,
            height=48,
            fit=ft.BoxFit.COVER,
            border_radius=8,
            visible=False,
        )
        self.player_cover_placeholder = ft.Container(
            content=ft.Icon(ft.Icons.MUSIC_NOTE_ROUNDED, color=SPOTIFY_GREEN, size=24),
            width=48,
            height=48,
            bgcolor=t["input"],
            border_radius=8,
            alignment=ft.Alignment(0, 0),
        )

        self.player_title_text = ft.Text(
            "Nenhuma música selecionada",
            size=13,
            weight=ft.FontWeight.BOLD,
            color=t["text_primary"],
            max_lines=1,
            overflow=ft.TextOverflow.ELLIPSIS,
        )
        self.player_artist_text = ft.Text(
            "Clique em uma faixa ou aperte Espaço",
            size=11,
            color=t["text_muted"],
            max_lines=1,
            overflow=ft.TextOverflow.ELLIPSIS,
        )

        # Botões do Mini Player sem foco de teclado (somente mouse)
        self.icon_shuffle = ft.Icon(
            ft.Icons.SHUFFLE_ROUNDED,
            color=SPOTIFY_GREEN if self.shuffle_enabled else t["text_muted"],
            size=20,
        )
        self.btn_shuffle = self._sem_foco(
            ft.Container(content=self.icon_shuffle, padding=8, border_radius=20),
            on_click=self._on_toggle_shuffle,
            tooltip="Ordem Aleatória (Atalho: S)",
        )

        self.icon_prev_track = ft.Icon(
            ft.Icons.SKIP_PREVIOUS_ROUNDED,
            color=t["text_primary"],
            size=26,
        )
        self.btn_prev_track = self._sem_foco(
            ft.Container(
                content=self.icon_prev_track,
                padding=6,
                border_radius=20,
                opacity=0.45,
            ),
            on_click=self._on_prev_track_click,
            tooltip="Faixa anterior (Atalho: ←)",
            disabled=True,
        )

        self.icon_play_pause = ft.Icon(
            ft.Icons.PLAY_CIRCLE_FILLED_ROUNDED,
            color=SPOTIFY_GREEN,
            size=40,
        )
        self.btn_play_pause = self._sem_foco(
            ft.Container(
                content=self.icon_play_pause,
                padding=4,
                border_radius=24,
                opacity=0.45,
            ),
            on_click=self._on_play_pause_click,
            tooltip="Reproduzir / Pausar (Atalho: Espaço)",
            disabled=True,
        )

        self.icon_next_track = ft.Icon(
            ft.Icons.SKIP_NEXT_ROUNDED,
            color=t["text_primary"],
            size=26,
        )
        self.btn_next_track = self._sem_foco(
            ft.Container(
                content=self.icon_next_track,
                padding=6,
                border_radius=20,
                opacity=0.45,
            ),
            on_click=self._on_next_track_click,
            tooltip="Próxima faixa (Atalho: →)",
            disabled=True,
        )

        rep_icon = (
            ft.Icons.REPEAT_ONE_ROUNDED if self.repeat_mode == "one" else ft.Icons.REPEAT_ROUNDED
        )
        rep_color = SPOTIFY_GREEN if self.repeat_mode != "off" else t["text_muted"]
        self.icon_repeat = ft.Icon(rep_icon, color=rep_color, size=20)
        self.btn_repeat = self._sem_foco(
            ft.Container(content=self.icon_repeat, padding=8, border_radius=20),
            on_click=self._on_toggle_repeat,
            tooltip="Repetir (Atalho: R)",
        )

        # Barra de progresso customizada (0% foco de teclado)
        self.progress_track = ft.Container(
            width=self._progress_bar_width,
            height=4,
            bgcolor=t["nav_inactive"],
            border_radius=2,
            top=8,
            left=0,
        )
        self.progress_fill = ft.Container(
            width=0,
            height=4,
            bgcolor=SPOTIFY_GREEN,
            border_radius=2,
            top=8,
            left=0,
        )
        self.progress_thumb = ft.Container(
            width=12,
            height=12,
            bgcolor=SPOTIFY_GREEN,
            border_radius=6,
            top=4,
            left=0,
        )
        self.progress_bar_stack = ft.Stack(
            width=self._progress_bar_width,
            height=20,
            controls=[self.progress_track, self.progress_fill, self.progress_thumb],
        )
        self.player_slider = ft.GestureDetector(
            mouse_cursor=ft.MouseCursor.CLICK,
            on_tap_down=self._on_progress_tap,
            on_horizontal_drag_start=self._on_progress_drag_start,
            on_horizontal_drag_update=self._on_progress_drag_update,
            on_horizontal_drag_end=self._on_progress_drag_end,
            content=self.progress_bar_stack,
        )

        self.player_time_text = ft.Text(
            "00:00 / 00:00", size=11, color=t["text_muted"]
        )

        self.sleep_badge_text = ft.Text(
            "", size=10, weight=ft.FontWeight.BOLD, color=SPOTIFY_GREEN, visible=False
        )

        # Sleep Timer sem foco (GestureDetector -> AlertDialog)
        self.icon_sleep_timer = ft.Icon(
            ft.Icons.BEDTIME_OUTLINED,
            color=t["text_muted"],
            size=20,
        )
        self.btn_sleep_timer = self._sem_foco(
            ft.Container(
                content=self.icon_sleep_timer,
                padding=6,
                border_radius=20,
                alignment=ft.Alignment(0, 0),
            ),
            on_click=self._open_sleep_timer_menu,
            tooltip="Sleep Timer (Pausar automaticamente)",
        )

        self.icon_lyrics = ft.Icon(
            ft.Icons.LYRICS_OUTLINED, color=t["text_muted"], size=20
        )
        self.btn_lyrics = self._sem_foco(
            ft.Container(content=self.icon_lyrics, padding=8, border_radius=20),
            on_click=self._toggle_lyrics_panel,
            tooltip="Mostrar/Ocultar Letra (.lrc)",
        )

        self.icon_mute = ft.Icon(
            ft.Icons.VOLUME_OFF_ROUNDED if self.is_muted else ft.Icons.VOLUME_UP_ROUNDED,
            color=t["text_muted"],
            size=20,
        )
        self.btn_mute = self._sem_foco(
            ft.Container(
                content=self.icon_mute,
                padding=ft.Padding.symmetric(horizontal=6, vertical=6),
                border_radius=20,
                alignment=ft.Alignment(0, 0),
            ),
            on_click=self._on_toggle_mute,
            tooltip="Silenciar / Ativar som (Atalho: M)",
        )

        # Barra de volume customizada (0% foco de teclado)
        self.volume_track = ft.Container(
            width=self._volume_bar_width,
            height=4,
            bgcolor=t["nav_inactive"],
            border_radius=2,
            top=8,
            left=0,
        )
        self.volume_fill = ft.Container(
            width=self.volume_level * self._volume_bar_width,
            height=4,
            bgcolor=SPOTIFY_GREEN,
            border_radius=2,
            top=8,
            left=0,
        )
        self.volume_thumb = ft.Container(
            width=12,
            height=12,
            bgcolor=SPOTIFY_GREEN,
            border_radius=6,
            top=4,
            left=max(
                0.0,
                min(
                    self._volume_bar_width - 12.0,
                    (self.volume_level * self._volume_bar_width) - 6.0,
                ),
            ),
        )
        self.volume_bar_stack = ft.Stack(
            width=self._volume_bar_width,
            height=20,
            controls=[self.volume_track, self.volume_fill, self.volume_thumb],
        )
        self.volume_slider = ft.GestureDetector(
            mouse_cursor=ft.MouseCursor.CLICK,
            on_tap_down=self._apply_volume_from_event,
            on_horizontal_drag_update=self._apply_volume_from_event,
            content=self.volume_bar_stack,
        )

        volume_group = ft.Container(
            padding=ft.Padding.only(right=8),
            content=ft.Row(
                controls=[self.btn_mute, self.volume_slider],
                spacing=4,
                tight=True,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )

        self.mini_player_card = ft.Container(
            bgcolor=t["player_bg"],
            padding=ft.Padding.symmetric(horizontal=14, vertical=8),
            border_radius=14,
            border=ft.Border.all(1, t["terminal_border"]),
            content=ft.Row(
                controls=[
                    self.player_cover_placeholder,
                    self.player_cover_img,
                    ft.Column(
                        controls=[self.player_title_text, self.player_artist_text],
                        spacing=2,
                        width=175,
                    ),
                    ft.Row(
                        controls=[
                            self.btn_shuffle,
                            self.btn_prev_track,
                            self.btn_play_pause,
                            self.btn_next_track,
                            self.btn_repeat,
                        ],
                        spacing=0,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    ft.Container(
                        expand=True,
                        alignment=ft.Alignment(0, 0),
                        content=self.player_slider,
                    ),
                    self.player_time_text,
                    self.btn_lyrics,
                    self.btn_sleep_timer,
                    self.sleep_badge_text,
                    volume_group,
                ],
                spacing=6,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )

        self.library_card = ft.Container(
            bgcolor=t["card"],
            padding=16,
            border_radius=14,
            expand=True,
            content=ft.Column(
                controls=[
                    ft.Row(
                        controls=[
                            self.search_input,
                            self.btn_manage_playlist_tracks,
                            self.btn_auto_genre,
                            self.btn_new_playlist,
                            self.btn_export_playlist,
                            self.library_count_text,
                            self.btn_refresh_library,
                        ],
                        spacing=8,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    self.playlist_chips_row,
                    ft.Row(
                        controls=[self.tracks_list_view, self.lyrics_panel],
                        spacing=12,
                        expand=True,
                    ),
                ],
                spacing=10,
                expand=True,
            ),
        )

        self.container = ft.Column(
            controls=[self.library_card, self.mini_player_card],
            spacing=12,
            expand=True,
            visible=False,
        )
        return self.container

    def apply_theme(self, t: dict):
        self.library_card.bgcolor = t["card"]
        self.mini_player_card.bgcolor = t["player_bg"]
        self.mini_player_card.border = ft.Border.all(1, t["terminal_border"])
        self.lyrics_panel.bgcolor = t["chip_bg"]
        self.search_input.fill_color = t["input"]
        self.player_title_text.color = t["text_primary"]
        self.player_artist_text.color = t["text_muted"]
        self.player_cover_placeholder.bgcolor = t["input"]
        self.icon_prev_track.color = t["text_primary"]
        self.icon_next_track.color = t["text_primary"]
        self.icon_mute.color = t["text_muted"]
        self.progress_track.bgcolor = t["nav_inactive"]
        self.volume_track.bgcolor = t["nav_inactive"]
        if self.repeat_mode == "off":
            self.icon_repeat.color = t["text_muted"]
        if not self.shuffle_enabled:
            self.icon_shuffle.color = t["text_muted"]
        if not self.lyrics_visible:
            self.icon_lyrics.color = t["text_muted"]
        if not self.sleep_deadline and not self.sleep_stop_after_track:
            self.icon_sleep_timer.color = t["text_muted"]

        # Botões neutros do topo
        self._box_new_playlist.bgcolor = t["nav_inactive"]
        self._ico_new_playlist.color = t["text_primary"]
        self._txt_new_playlist.color = t["text_primary"]
        self._box_export_playlist.bgcolor = t["nav_inactive"]
        self._ico_export_playlist.color = t["text_primary"]
        self._txt_export_playlist.color = t["text_primary"]

        self._render_playlist_chips()
        self._render_library_list(self.visible_tracks)

    # ================= SLEEP TIMER =================
    def _open_sleep_timer_menu(self, e=None):
        def escolher(minutos: int):
            self._close_modal()
            self._set_sleep_timer(minutos)

        dlg = ft.AlertDialog(
            title=ft.Text("Sleep Timer"),
            content=ft.Column(
                controls=[
                    ft.ListTile(title=ft.Text("Desativar Timer"), on_click=lambda _: escolher(0)),
                    ft.ListTile(title=ft.Text("Ao fim desta música"), on_click=lambda _: escolher(-1)),
                    ft.ListTile(title=ft.Text("15 minutos"), on_click=lambda _: escolher(15)),
                    ft.ListTile(title=ft.Text("30 minutos"), on_click=lambda _: escolher(30)),
                    ft.ListTile(title=ft.Text("45 minutos"), on_click=lambda _: escolher(45)),
                    ft.ListTile(title=ft.Text("60 minutos"), on_click=lambda _: escolher(60)),
                ],
                tight=True,
                width=280,
            ),
            actions=[
                ft.TextButton(content="Fechar", on_click=lambda _: self._close_modal())
            ],
        )
        self._open_modal(dlg)

    def _set_sleep_timer(self, minutos: int):
        t = self.themes[self._get_theme()]
        if minutos == 0:
            self.sleep_deadline = None
            self.sleep_stop_after_track = False
            self.icon_sleep_timer.icon = ft.Icons.BEDTIME_OUTLINED
            self.icon_sleep_timer.color = t["text_muted"]
            self.sleep_badge_text.visible = False
        elif minutos == -1:
            self.sleep_deadline = None
            self.sleep_stop_after_track = True
            self.icon_sleep_timer.icon = ft.Icons.BEDTIME_ROUNDED
            self.icon_sleep_timer.color = SPOTIFY_GREEN
            self.sleep_badge_text.value = "1 faixa"
            self.sleep_badge_text.visible = True
        else:
            self.sleep_stop_after_track = False
            self.sleep_deadline = time.monotonic() + (minutos * 60)
            self.icon_sleep_timer.icon = ft.Icons.BEDTIME_ROUNDED
            self.icon_sleep_timer.color = SPOTIFY_GREEN
            self.sleep_badge_text.value = f"{minutos}m"
            self.sleep_badge_text.visible = True
        self.page.update()

    # ================= MENU DE OPÇÕES DA MÚSICA (3 PONTOS SEM FOCO) =================
    def _open_track_options_menu(self, track: dict, in_custom_pl: bool, current_pl_name: str):
        def acao(fn):
            self._close_modal()
            fn()

        opcoes = [
            ft.ListTile(
                leading=ft.Icon(ft.Icons.PLAYLIST_ADD_ROUNDED, color=SPOTIFY_GREEN),
                title=ft.Text("Adicionar a uma Playlist..."),
                on_click=lambda _: acao(lambda: self._open_add_to_playlist_modal(track)),
            ),
            ft.ListTile(
                leading=ft.Icon(ft.Icons.EDIT_ROUNDED),
                title=ft.Text("Editar Informações (Tags / Capa)"),
                on_click=lambda _: acao(lambda: self._open_edit_metadata_dialog(track)),
            ),
            ft.ListTile(
                leading=ft.Icon(ft.Icons.AUTO_FIX_HIGH_ROUNDED, color=SPOTIFY_GREEN),
                title=ft.Text("Gerar Letra com IA (Whisper)..."),
                on_click=lambda _: acao(lambda: self._open_whisper_model_dialog(track)),
            ),
        ]

        if track.get("has_lrc"):
            opcoes.extend(
                [
                    ft.ListTile(
                        leading=ft.Icon(ft.Icons.EDIT_NOTE_ROUNDED),
                        title=ft.Text("Editar Letra (.lrc)"),
                        on_click=lambda _: acao(lambda: self._open_edit_lrc_dialog(track)),
                    ),
                    ft.ListTile(
                        leading=ft.Icon(ft.Icons.LYRICS_OUTLINED),
                        title=ft.Text("Excluir Letra (.lrc)"),
                        on_click=lambda _: acao(lambda: self._confirm_delete_lrc(track)),
                    ),
                ]
            )

        opcoes.append(
            ft.ListTile(
                leading=ft.Icon(ft.Icons.FOLDER_OPEN_ROUNDED),
                title=ft.Text("Abrir no Explorer (Diretório)"),
                on_click=lambda _: acao(lambda: self._reveal_in_explorer(track)),
            )
        )

        if in_custom_pl:
            opcoes.append(
                ft.ListTile(
                    leading=ft.Icon(ft.Icons.PLAYLIST_REMOVE_ROUNDED),
                    title=ft.Text(f"Remover de '{current_pl_name}'"),
                    on_click=lambda _: acao(
                        lambda: self._remove_from_current_pl(current_pl_name, track)
                    ),
                )
            )

        opcoes.append(
            ft.ListTile(
                leading=ft.Icon(ft.Icons.DELETE_FOREVER_ROUNDED, color=ft.Colors.RED_400),
                title=ft.Text("Excluir Arquivo do Disco", color=ft.Colors.RED_400),
                on_click=lambda _: acao(lambda: self._confirm_delete_track_from_disk(track)),
            )
        )

        dlg = ft.AlertDialog(
            title=ft.Text(track["title"], max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
            content=ft.Column(controls=opcoes, tight=True, width=340),
            actions=[
                ft.TextButton(content="Fechar", on_click=lambda _: self._close_modal())
            ],
        )
        self._open_modal(dlg)

    # ================= WHISPER IA (.LRC) & CACHE DE MODELOS =================
    def _open_whisper_model_dialog(self, track: dict):
        if not track or self.is_generating_whisper:
            return

        modelos_cache_col = ft.Column(spacing=4)

        def atualizar_lista_modelos_cache():
            modelos_cache_col.controls.clear()
            baixados = listar_modelos_whisper_baixados()
            if not baixados:
                modelos_cache_col.controls.append(
                    ft.Text("Nenhum modelo baixado no cache ainda.", size=11)
                )
            else:
                for m in baixados:
                    m_id = m["model_size"]
                    tam = m["size_mb"]
                    tam_str = f"{tam / 1024:.2f} GB" if tam >= 1024 else f"{tam:.0f} MB"
                    modelos_cache_col.controls.append(
                        ft.Row(
                            controls=[
                                ft.Icon(ft.Icons.STORAGE_ROUNDED, size=15, color=SPOTIFY_GREEN),
                                ft.Text(f"Modelo '{m_id}' ({tam_str})", size=12, expand=True),
                                ft.IconButton(
                                    icon=ft.Icons.DELETE_FOREVER_ROUNDED,
                                    icon_color=ft.Colors.RED_400,
                                    icon_size=18,
                                    tooltip=f"Excluir modelo '{m_id}' para liberar espaço",
                                    on_click=lambda e, mid=m_id: remover_modelo(mid),
                                ),
                            ],
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        )
                    )

        def remover_modelo(mid: str):
            ok, msg = excluir_modelo_whisper(mid)
            atualizar_lista_modelos_cache()
            self.page.show_dialog(
                ft.SnackBar(
                    content=ft.Text(msg),
                    bgcolor=SPOTIFY_GREEN if ok else ft.Colors.RED_400,
                )
            )
            self.page.update()

        def iniciar_com_modelo(modelo: str):
            self._close_modal()
            self._gerar_lrc_whisper_para_track(track, model_size=modelo)

        atualizar_lista_modelos_cache()

        demucs_switch = ft.Switch(
            label="Isolar voz antes de transcrever (Demucs)",
            value=False,
            active_color=SPOTIFY_GREEN,
        )
        demucs_aviso = ft.Text(
            "Opcional: melhora a precisão em músicas com batida forte, mas pode demorar bem mais.",
            size=11,
            color=ft.Colors.AMBER_400,
        )

        def iniciar_com_modelo(modelo: str):
            self._close_modal()
            self._gerar_lrc_whisper_para_track(
                track,
                model_size=modelo,
                use_demucs=bool(demucs_switch.value),
            )

        dlg = ft.AlertDialog(
            modal=True,
            title=ft.Text("Gerar Letra Sincronizada com IA"),
            content=ft.Column(
                controls=[
                    ft.Text(
                        f"Música: {track['title']}",
                        weight=ft.FontWeight.BOLD,
                        size=13,
                    ),
                    ft.Text(
                        "Escolha a qualidade da transcrição do Whisper:",
                        size=12,
                    ),
                    ft.ListTile(
                        leading=ft.Icon(ft.Icons.BOLT_ROUNDED, color=SPOTIFY_GREEN),
                        title=ft.Text("Rápido (Modelo Small)"),
                        subtitle=ft.Text("Menor e mais rápido (~460 MB), menor precisão."),
                        on_click=lambda _: iniciar_com_modelo("small"),
                    ),
                    ft.ListTile(
                        leading=ft.Icon(ft.Icons.AUTO_AWESOME_ROUNDED, color=SPOTIFY_GREEN),
                        title=ft.Text("Alta Precisão (Modelo Large-v3)"),
                        subtitle=ft.Text("Maior e mais demorado (~3 GB), máxima precisão."),
                        on_click=lambda _: iniciar_com_modelo("large-v3"),
                    ),
                    ft.Divider(),
                    demucs_switch,
                    demucs_aviso,
                    ft.Divider(),
                    ft.Divider(),
                    ft.Text(
                        "Modelos salvos no computador (liberar espaço):",
                        size=12,
                        weight=ft.FontWeight.BOLD,
                    ),
                    modelos_cache_col,
                ],
                tight=True,
                width=440,
                spacing=6,
            ),
            actions=[
                ft.TextButton(content="Fechar", on_click=lambda _: self._close_modal())
            ],
        )
        self._open_modal(dlg)

    def _gerar_lrc_whisper_para_track(
        self,
        track: dict,
        model_size: str = "small",
        use_demucs: bool = False,
    ):
        if self.is_generating_whisper:
            return

        self.is_generating_whisper = True
        self.whisper_status_msg = f"Iniciando Whisper ({model_size}) para '{track['title']}'..."
        if not self.lyrics_visible:
            self._toggle_lyrics_panel()
        else:
            self._render_lyrics_lines()
            self.page.update()

        def tarefa():
            def on_status(msg: str):
                self.whisper_status_msg = msg
                self._render_lyrics_lines()
                try:
                    self.page.update()
                except RuntimeError:
                    pass

            ok, resultado = gerar_lrc_com_whisper(
                track["path"],
                model_size=model_size,
                status_callback=on_status,
                use_demucs=use_demucs,
            )
            self.is_generating_whisper = False
            self.whisper_status_msg = ""

            if ok:
                track["has_lrc"] = True
                track["lrc_path"] = resultado
                if (
                    self.current_playing_track
                    and self.current_playing_track["path"] == track["path"]
                ):
                    self.current_lyrics = parse_lrc_file(resultado)
                    self.active_lyric_idx = -1
                self._render_lyrics_lines()
                self._render_library_list(self.visible_tracks)
                notificar_windows(
                    "Transcrição Feita!",
                    f"A letra (.lrc) de '{track['title']}' foi gerada com sucesso.",
                )
                self.page.show_dialog(
                    ft.SnackBar(
                        content=ft.Text(f"Letra (.lrc) gerada com sucesso ({model_size})!"),
                        bgcolor=SPOTIFY_GREEN,
                    )
                )
            else:
                self._render_lyrics_lines()
                self.page.show_dialog(
                    ft.SnackBar(
                        content=ft.Text(resultado),
                        bgcolor=ft.Colors.RED_400,
                    )
                )

        self.page.run_thread(tarefa)

    # ================= EDITAR E EXCLUIR LETRA (.LRC) =================
    def _open_edit_lrc_dialog(self, track: dict | None):
        if not track:
            return
        lrc_path = track.get("lrc_path") or (os.path.splitext(track["path"])[0] + ".lrc")
        conteudo_atual = ""
        if os.path.exists(lrc_path):
            try:
                with open(lrc_path, "r", encoding="utf-8", errors="replace") as f:
                    conteudo_atual = f.read()
            except Exception:
                pass

        editor_field = ft.TextField(
            value=conteudo_atual,
            multiline=True,
            min_lines=14,
            max_lines=20,
            autofocus=True,
            text_style=ft.TextStyle(font_family="Consolas", size=12),
            hint_text="[00:05.00] Exemplo de linha sincronizada...",
        )

        def salvar_lrc(ev=None):
            texto_bruto = (editor_field.value or "").strip()
            self._close_modal()
            if not texto_bruto:
                return

            regex_ts = re.compile(r"^\[(\d+):(\d+(?:\.\d+)?)\]\s*(.*)$")
            entradas = []
            for raw_line in texto_bruto.splitlines():
                linha = raw_line.strip()
                if not linha:
                    continue
                m = regex_ts.match(linha)
                if m:
                    mins = int(m.group(1))
                    secs = float(m.group(2))
                    ms = int((mins * 60 + secs) * 1000)
                    txt = m.group(3).strip() or "♪"
                    entradas.append((ms, f"[{mins:02d}:{secs:05.2f}] {txt}"))
                else:
                    entradas.append((0, f"[00:00.00] {linha}"))

            entradas.sort(key=lambda x: x[0])
            texto_formatado = "\n".join(item[1] for item in entradas) + "\n"

            try:
                with open(lrc_path, "w", encoding="utf-8") as f:
                    f.write(texto_formatado)
                track["has_lrc"] = True
                track["lrc_path"] = lrc_path
                if (
                    self.current_playing_track
                    and self.current_playing_track["path"] == track["path"]
                ):
                    self.current_lyrics = parse_lrc_file(lrc_path)
                    self.active_lyric_idx = -1
                self._render_lyrics_lines()
                self._render_library_list(self.visible_tracks)
                self.page.show_dialog(
                    ft.SnackBar(
                        content=ft.Text("Letra sincronizada (.lrc) salva e ordenada!"),
                        bgcolor=SPOTIFY_GREEN,
                    )
                )
            except Exception as err:
                self.page.show_dialog(
                    ft.SnackBar(
                        content=ft.Text(f"Erro ao salvar .lrc: {err}"),
                        bgcolor=ft.Colors.RED_400,
                    )
                )

        dlg = ft.AlertDialog(
            modal=True,
            title=ft.Text(f"Editar Letra — {track['title']}"),
            content=ft.Column(
                controls=[
                    ft.Text(
                        "Formato de tempo: [mm:ss.xx] Texto da letra (ex: [00:08.50] Primeira frase)",
                        size=11,
                        color=SPOTIFY_GREEN,
                    ),
                    ft.Container(width=520, content=editor_field),
                ],
                tight=True,
                spacing=6,
            ),
            actions=[
                ft.TextButton(content="Cancelar", on_click=lambda _: self._close_modal()),
                ft.Button(
                    content="Salvar Letra",
                    style=ft.ButtonStyle(bgcolor=SPOTIFY_GREEN, color="#000000"),
                    on_click=salvar_lrc,
                ),
            ],
        )
        self._open_modal(dlg)

    def _confirm_delete_lrc(self, track: dict | None):
        if not track:
            return
        lrc_path = track.get("lrc_path", "")
        if not lrc_path or not os.path.exists(lrc_path):
            return

        def confirmar(e):
            self._close_modal()
            try:
                os.remove(lrc_path)
            except Exception as err:
                self.page.show_dialog(
                    ft.SnackBar(
                        content=ft.Text(f"Erro ao excluir .lrc: {err}"),
                        bgcolor=ft.Colors.RED_400,
                    )
                )
                return

            track["has_lrc"] = False
            if (
                self.current_playing_track
                and self.current_playing_track["path"] == track["path"]
            ):
                self.current_lyrics = []
                self.active_lyric_idx = -1
            self._render_lyrics_lines()
            self._render_library_list(self.visible_tracks)
            self.page.show_dialog(
                ft.SnackBar(
                    content=ft.Text("Arquivo de letra (.lrc) excluído."),
                    bgcolor=SPOTIFY_GREEN,
                )
            )

        dlg = ft.AlertDialog(
            modal=True,
            title=ft.Text("Excluir letra sincronizada?"),
            content=ft.Text(
                f"Deseja remover o arquivo .lrc de '{track['title']}'?\n"
                "Você poderá gerar outro novamente quando quiser."
            ),
            actions=[
                ft.TextButton(content="Cancelar", on_click=lambda _: self._close_modal()),
                ft.Button(
                    content="Excluir Letra",
                    style=ft.ButtonStyle(bgcolor=ft.Colors.RED_400, color="#FFFFFF"),
                    on_click=confirmar,
                ),
            ],
        )
        self._open_modal(dlg)

    # ================= EDITOR DE METADADOS (TAGS + CAPA) =================
    def _open_edit_metadata_dialog(self, track: dict):
        nova_capa_selecionada = {"path": None}
        capa_label = ft.Text("Capa atual mantida", size=12)

        def salvar_tags(e=None):
            ok, msg = atualizar_metadados_arquivo(
                file_path=track["path"],
                novo_titulo=titulo_field.value or "",
                novo_artista=artista_field.value or "",
                novo_genero=genero_field.value or "",
                nova_capa_path=nova_capa_selecionada["path"],
            )
            self._close_modal()
            if ok:
                self.refresh_library(force=True)
                if (
                    self.current_playing_track
                    and os.path.abspath(self.current_playing_track["path"])
                    == os.path.abspath(track["path"])
                ):
                    self.player_title_text.value = titulo_field.value or track["title"]
                    self.player_artist_text.value = artista_field.value or track["artist"]
                    capa_b64 = get_track_cover(track["path"])
                    if capa_b64:
                        self.player_cover_img.src = f"data:image/jpeg;base64,{capa_b64}"
                        self.player_cover_img.visible = True
                        self.player_cover_placeholder.visible = False
                    self.page.update()

            self.page.show_dialog(
                ft.SnackBar(
                    content=ft.Text(msg),
                    bgcolor=SPOTIFY_GREEN if ok else ft.Colors.RED_400,
                )
            )

        titulo_field = ft.TextField(
            label="Título da Música",
            value=track["title"],
            autofocus=True,
            on_submit=salvar_tags,
        )
        artista_field = ft.TextField(
            label="Artista",
            value=track["artist"],
            on_submit=salvar_tags,
        )
        genero_field = ft.TextField(
            label="Gênero Musical",
            value=track["genre"],
            on_submit=salvar_tags,
        )

        async def escolher_nova_capa(e):
            arquivos = await self.folder_picker.pick_files(
                dialog_title="Escolha a nova imagem de capa",
                allowed_extensions=["jpg", "jpeg", "png"],
            )
            if arquivos:
                nova_capa_selecionada["path"] = arquivos[0].path
                capa_label.value = f"Nova capa: {arquivos[0].name}"
                self.page.update()

        dlg = ft.AlertDialog(
            modal=True,
            title=ft.Text("Editar Informações da Música"),
            content=ft.Column(
                controls=[
                    titulo_field,
                    artista_field,
                    genero_field,
                    ft.Row(
                        controls=[
                            ft.OutlinedButton(
                                content="Alterar Capa",
                                icon=ft.Icons.IMAGE_ROUNDED,
                                on_click=escolher_nova_capa,
                            ),
                            capa_label,
                        ],
                        spacing=10,
                    ),
                ],
                tight=True,
                width=420,
                spacing=10,
            ),
            actions=[
                ft.TextButton(content="Cancelar", on_click=lambda _: self._close_modal()),
                ft.Button(
                    content="Salvar Alterações",
                    style=ft.ButtonStyle(bgcolor=SPOTIFY_GREEN, color="#000000"),
                    on_click=salvar_tags,
                ),
            ],
        )
        self._open_modal(dlg)

    # ================= EXPORTAR PLAYLIST PARA PASTA / PENDRIVE =================
    async def _on_export_current_view(self, e):
        if not self.visible_tracks:
            self.page.show_dialog(
                ft.SnackBar(content=ft.Text("Nenhuma música na lista atual para exportar."))
            )
            return

        destino = await self.folder_picker.get_directory_path(
            dialog_title="Selecione a pasta de destino ou Pendrive para exportar"
        )
        if not destino:
            return

        copiadas = 0
        for idx, tr in enumerate(self.visible_tracks, start=1):
            src_path = tr["path"]
            if os.path.exists(src_path):
                nome_limpo = os.path.basename(src_path)
                dst_name = f"{idx:02d} - {nome_limpo}"
                try:
                    shutil.copy2(src_path, os.path.join(destino, dst_name))
                    copiadas += 1
                except Exception:
                    pass

        self.page.show_dialog(
            ft.SnackBar(
                content=ft.Text(f"{copiadas} música(s) exportada(s) para '{destino}'!"),
                bgcolor=SPOTIFY_GREEN,
            )
        )

    # ================= ATALHOS DE TECLADO =================
    def _on_keyboard_shortcut(self, e: ft.KeyboardEvent):
        if not self.container.visible:
            return
        if self._modal_open or getattr(self.search_input, "focused", False):
            return

        key = (e.key or "").lower()
        if key == " ":
            self.page.run_task(self._on_play_pause_click, None)
        elif key == "arrow right":
            self.page.run_task(self._on_next_track_click, None)
        elif key == "arrow left":
            self.page.run_task(self._on_prev_track_click, None)
        elif key == "m":
            self._on_toggle_mute(None)
        elif key == "s":
            self._on_toggle_shuffle(None)
        elif key == "r":
            self._on_toggle_repeat(None)

    # ================= SCAN, FILTROS & PLAYLISTS =================
    def refresh_library(self, force: bool = False):
        if self.all_tracks and not force:
            return

        pasta = self._get_output_path()
        self.all_tracks = scan_music_library(pasta)
        self.playlists = load_playlists()

        if not self._session_restored:
            self._session_restored = True
            self._restore_last_player_session()

        self._render_playlist_chips()
        self._apply_filters()

    def _restore_last_player_session(self):
        cfg = load_config()

        # Restaura última playlist / filtro selecionado
        saved_filter = cfg.get("last_selected_filter", "ALL")
        if saved_filter == "ALL":
            self.selected_filter = "ALL"
        elif saved_filter.startswith("PL:"):
            pl_name = saved_filter.split(":", 1)[1]
            if pl_name in self.playlists:
                self.selected_filter = saved_filter
        elif saved_filter.startswith("FOLDER:"):
            pasta_nome = saved_filter.split(":", 1)[1]
            if any(tr["folder"] == pasta_nome for tr in self.all_tracks):
                self.selected_filter = saved_filter

        last_path = cfg.get("last_track_path", "")
        last_pos = int(cfg.get("last_track_pos_ms", 0))
        if not last_path:
            return

        norm_last = os.path.abspath(last_path)
        encontrada = next(
            (tr for tr in self.all_tracks if os.path.abspath(tr["path"]) == norm_last),
            None,
        )
        if not encontrada:
            return

        self.current_playing_track = encontrada
        self.player_title_text.value = encontrada["title"]
        self.player_artist_text.value = encontrada["artist"]
        self._set_player_controls_disabled(False)

        dur_ms = int(encontrada.get("duration_ms", 0))
        self.current_duration_ms = dur_ms
        self.pending_seek_ms = last_pos
        self.current_position_ms = last_pos

        if dur_ms > 0:
            pct = min(100.0, max(0.0, (last_pos / dur_ms) * 100.0)) if last_pos > 0 else 0.0
            self._update_progress_visual(pct)
            cur_s = last_pos // 1000
            tot_s = dur_ms // 1000
            self.player_time_text.value = (
                f"{cur_s // 60:02d}:{cur_s % 60:02d} / {tot_s // 60:02d}:{tot_s % 60:02d}"
            )

        capa_b64 = get_track_cover(encontrada["path"])
        if capa_b64:
            self.player_cover_img.src = f"data:image/jpeg;base64,{capa_b64}"
            self.player_cover_img.visible = True
            self.player_cover_placeholder.visible = False

        self.audio_player.src = norm_last
        # Carrega a letra (.lrc) da última música restaurada, se existir
        lrc_path = encontrada.get("lrc_path") or (
            os.path.splitext(encontrada["path"])[0] + ".lrc"
        )
        if os.path.exists(lrc_path):
            self.current_lyrics = parse_lrc_file(lrc_path)
        else:
            self.current_lyrics = []
        self.active_lyric_idx = -1

    def _on_auto_generate_genres(self, e):
        if not self.all_tracks:
            self.refresh_library()

        self.btn_auto_genre.on_tap = None
        self._txt_auto_genre.value = "Identificando Gêneros..."
        self._box_auto_genre.opacity = 0.65
        self.page.update()

        def tarefa_generos():
            self.all_tracks = enriquecer_generos_biblioteca(self.all_tracks)
            self.playlists, criadas = generate_genre_playlists(self.all_tracks)

            self.btn_auto_genre.on_tap = self._on_auto_generate_genres
            self._txt_auto_genre.value = "Auto-Playlists por Gênero"
            self._box_auto_genre.opacity = 1.0
            self._render_playlist_chips()
            self._apply_filters()
            self.page.show_dialog(
                ft.SnackBar(
                    content=ft.Text(f"{criadas} playlist(s) por gênero atualizada(s)!"),
                    bgcolor=SPOTIFY_GREEN,
                )
            )

        self.page.run_thread(tarefa_generos)

    def _on_open_new_playlist_dialog(self, e):
        def confirmar(ev=None):
            nome = (nome_field.value or "").strip()
            self._close_modal()
            if nome:
                self.playlists = create_playlist(nome, is_smart=False)
                self._select_filter(f"PL:{nome}")

        nome_field = ft.TextField(
            label="Nome da Playlist",
            hint_text="Ex: Favoritas, Treino, Viagem...",
            autofocus=True,
            on_submit=confirmar,
        )

        dlg = ft.AlertDialog(
            modal=True,
            title=ft.Text("Criar Nova Playlist"),
            content=nome_field,
            actions=[
                ft.TextButton(content="Cancelar", on_click=lambda _: self._close_modal()),
                ft.Button(
                    content="Criar",
                    style=ft.ButtonStyle(bgcolor=SPOTIFY_GREEN, color="#000000"),
                    on_click=confirmar,
                ),
            ],
        )
        self._open_modal(dlg)

    def _on_open_bulk_add_dialog(self, e=None):
        if not self.selected_filter.startswith("PL:"):
            return
        pl_nome = self.selected_filter.split(":", 1)[1]
        atuais_set = {
            os.path.abspath(p)
            for p in self.playlists.get(pl_nome, {}).get("tracks", [])
        }

        checkboxes = []
        for tr in self.all_tracks:
            norm_p = os.path.abspath(tr["path"])
            cb = ft.Checkbox(
                label=f"{tr['title']} — {tr['artist']}",
                value=(norm_p in atuais_set),
                active_color=SPOTIFY_GREEN,
                data=norm_p,
            )
            checkboxes.append(cb)

        def salvar_selecao(ev):
            selecionados = [cb.data for cb in checkboxes if cb.value]
            self.playlists = set_playlist_tracks(pl_nome, selecionados)
            self._close_modal()
            self._render_playlist_chips()
            self._apply_filters()

        dlg = ft.AlertDialog(
            modal=True,
            title=ft.Text(f"Músicas na playlist '{pl_nome}'"),
            content=ft.Container(
                width=450,
                height=340,
                content=ft.ListView(controls=checkboxes, spacing=4),
            ),
            actions=[
                ft.TextButton(content="Cancelar", on_click=lambda _: self._close_modal()),
                ft.Button(
                    content="Salvar Playlist",
                    style=ft.ButtonStyle(bgcolor=SPOTIFY_GREEN, color="#000000"),
                    on_click=salvar_selecao,
                ),
            ],
        )
        self._open_modal(dlg)

    def _on_delete_playlist(self, pl_name: str):
        self.playlists = delete_playlist(pl_name)
        if self.selected_filter == f"PL:{pl_name}":
            self.selected_filter = "ALL"
            save_config({"last_selected_filter": "ALL"})
        self._render_playlist_chips()
        self._apply_filters()

    def _select_filter(self, filter_key: str):
        self.selected_filter = filter_key
        save_config({"last_selected_filter": filter_key})
        self._render_playlist_chips()
        self._apply_filters()

    def _render_playlist_chips(self):
        t = self.themes[self._get_theme()]
        self.playlist_chips_row.controls.clear()

        def make_chip(label: str, key: str, icon=None, deletable: bool = False):
            ativo = self.selected_filter == key
            controls = []
            if icon:
                controls.append(
                    ft.Icon(icon, size=14, color="#000000" if ativo else SPOTIFY_GREEN)
                )
            controls.append(
                ft.Text(
                    label,
                    size=12,
                    weight=ft.FontWeight.BOLD if ativo else ft.FontWeight.NORMAL,
                    color="#000000" if ativo else t["text_primary"],
                )
            )
            if deletable:
                controls.append(
                    ft.GestureDetector(
                        on_tap=lambda e, p=label: self._on_delete_playlist(p),
                        content=ft.Icon(
                            ft.Icons.CLOSE_ROUNDED,
                            size=14,
                            color="#000000" if ativo else t["text_muted"],
                        ),
                    )
                )
            return ft.Container(
                bgcolor=SPOTIFY_GREEN if ativo else t["chip_bg"],
                padding=ft.Padding.symmetric(horizontal=12, vertical=6),
                border_radius=16,
                on_click=lambda e, k=key: self._select_filter(k),
                content=ft.Row(controls=controls, spacing=6, tight=True),
            )

        self.playlist_chips_row.controls.append(
            make_chip(f"Todas ({len(self.all_tracks)})", "ALL", ft.Icons.LIBRARY_MUSIC_ROUNDED)
        )

        pastas = sorted({tr["folder"] for tr in self.all_tracks if tr["folder"] != "Raiz"})
        for p in pastas:
            self.playlist_chips_row.controls.append(
                make_chip(p, f"FOLDER:{p}", ft.Icons.FOLDER_ROUNDED)
            )

        for pl_name, pl_data in self.playlists.items():
            is_smart = pl_data.get("is_smart", False)
            ico = ft.Icons.AUTO_AWESOME_ROUNDED if is_smart else ft.Icons.QUEUE_MUSIC_ROUNDED
            self.playlist_chips_row.controls.append(
                make_chip(pl_name, f"PL:{pl_name}", ico, deletable=True)
            )

    def _on_search_library(self, e):
        self._apply_filters()

    def _apply_filters(self):
        base = list(self.all_tracks)

        if self.selected_filter.startswith("PL:"):
            pl_nome = self.selected_filter.split(":", 1)[1]
            is_smart = self.playlists.get(pl_nome, {}).get("is_smart", False)
            self.btn_manage_playlist_tracks.visible = not is_smart

            tracks_por_path = {os.path.abspath(tr["path"]): tr for tr in base}
            ordered = []
            for p in self.playlists.get(pl_nome, {}).get("tracks", []):
                tr = tracks_por_path.get(os.path.abspath(p))
                if tr:
                    ordered.append(tr)
            base = ordered
        else:
            self.btn_manage_playlist_tracks.visible = False
            if self.selected_filter.startswith("FOLDER:"):
                pasta_alvo = self.selected_filter.split(":", 1)[1]
                base = [tr for tr in base if tr["folder"] == pasta_alvo]

        termo = (self.search_input.value or "").strip().lower()
        if termo:
            base = [
                tr
                for tr in base
                if termo in tr["title"].lower()
                or termo in tr["artist"].lower()
                or termo in tr["genre"].lower()
                or termo in tr["folder"].lower()
            ]

        self.visible_tracks = base
        self._render_library_list(self.visible_tracks)

    # ================= AÇÕES DA FAIXA =================
    def _open_add_to_playlist_modal(self, track: dict):
        manuais = [
            name for name, data in self.playlists.items() if not data.get("is_smart", False)
        ]

        def adicionar_em(pl_name: str):
            self.playlists = add_track_to_playlist(pl_name, track["path"])
            self._close_modal()
            self.page.show_dialog(
                ft.SnackBar(
                    content=ft.Text(f"Adicionada à playlist '{pl_name}'!"),
                    bgcolor=SPOTIFY_GREEN,
                )
            )

        opcoes = [
            ft.ListTile(
                leading=ft.Icon(ft.Icons.QUEUE_MUSIC_ROUNDED, color=SPOTIFY_GREEN),
                title=ft.Text(name),
                on_click=lambda e, n=name: adicionar_em(n),
            )
            for name in manuais
        ]

        if not opcoes:
            opcoes.append(
                ft.Text(
                    "Nenhuma playlist manual criada ainda.\nClique em 'Nova Playlist' no topo.",
                    size=13,
                )
            )

        dlg = ft.AlertDialog(
            title=ft.Text(f"Adicionar '{track['title']}' à Playlist"),
            content=ft.Column(controls=opcoes, tight=True, width=340),
            actions=[
                ft.TextButton(content="Fechar", on_click=lambda _: self._close_modal())
            ],
        )
        self._open_modal(dlg)

    def _reveal_in_explorer(self, track: dict):
        caminho = os.path.abspath(track["path"])
        if os.name == "nt" and os.path.exists(caminho):
            subprocess.Popen(["explorer", "/select,", caminho])

    def _confirm_delete_track_from_disk(self, track: dict):
        def confirmar_exclusao(e):
            self._close_modal()
            caminho = os.path.abspath(track["path"])
            try:
                if os.path.exists(caminho):
                    os.remove(caminho)
                lrc = track.get("lrc_path", "")
                if lrc and os.path.exists(lrc):
                    os.remove(lrc)
            except Exception as err:
                self.page.show_dialog(
                    ft.SnackBar(
                        content=ft.Text(f"Erro ao excluir arquivo: {err}"),
                        bgcolor=ft.Colors.RED_400,
                    )
                )
                return

            self.playlists = remove_deleted_track_everywhere(caminho)
            if (
                self.current_playing_track
                and os.path.abspath(self.current_playing_track["path"]) == caminho
            ):
                self.current_playing_track = None
                self.is_playing = False
                self._track_completed = False
                self.player_title_text.value = "Nenhuma música selecionada"
                self.player_artist_text.value = "Clique em uma faixa acima para ouvir"
                self.icon_play_pause.icon = ft.Icons.PLAY_CIRCLE_FILLED_ROUNDED
                self._set_player_controls_disabled(True)
                self._update_progress_visual(0)

            self.refresh_library(force=True)
            self.page.show_dialog(
                ft.SnackBar(
                    content=ft.Text("Arquivo excluído do computador."),
                    bgcolor=SPOTIFY_GREEN,
                )
            )

        dlg = ft.AlertDialog(
            modal=True,
            title=ft.Text("Excluir música do computador?"),
            content=ft.Text(
                f"O arquivo '{track['filename']}' será apagado permanentemente da pasta.\n"
                "Deseja continuar?"
            ),
            actions=[
                ft.TextButton(content="Cancelar", on_click=lambda _: self._close_modal()),
                ft.Button(
                    content="Excluir Permanentemente",
                    style=ft.ButtonStyle(bgcolor=ft.Colors.RED_400, color="#FFFFFF"),
                    on_click=confirmar_exclusao,
                ),
            ],
        )
        self._open_modal(dlg)

    def _move_track_order(self, pl_name: str, track: dict, direction: int):
        self.playlists = move_track_in_playlist(pl_name, track["path"], direction)
        self._apply_filters()

    def _remove_from_current_pl(self, pl_name: str, track: dict):
        self.playlists = remove_track_from_playlist(pl_name, track["path"])
        self._apply_filters()

    def _render_library_list(self, tracks: list[dict]):
        t = self.themes[self._get_theme()]
        self.tracks_list_view.controls.clear()
        self.library_count_text.value = f"{len(tracks)} música(s)"

        in_custom_pl = self.selected_filter.startswith("PL:")
        current_pl_name = self.selected_filter.split(":", 1)[1] if in_custom_pl else ""
        is_manual_pl = in_custom_pl and not self.playlists.get(current_pl_name, {}).get(
            "is_smart", False
        )

        self.btn_manage_playlist_tracks.visible = is_manual_pl

        if not tracks:
            empty_controls = [
                ft.Text(
                    "Nenhuma música neste filtro ainda.",
                    color=t["text_muted"],
                    size=14,
                )
            ]
            if is_manual_pl:
                empty_controls.append(
                    ft.Button(
                        content="Escolher Músicas para Esta Playlist",
                        icon=ft.Icons.ADD_ROUNDED,
                        style=ft.ButtonStyle(bgcolor=SPOTIFY_GREEN, color="#000000"),
                        on_click=self._on_open_bulk_add_dialog,
                    )
                )
            self.tracks_list_view.controls.append(
                ft.Container(
                    padding=40,
                    alignment=ft.Alignment(0, 0),
                    content=ft.Column(
                        controls=empty_controls,
                        horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                        spacing=12,
                    ),
                )
            )
            self.page.update()
            return

        for idx, tr in enumerate(tracks):
            is_current = (
                self.current_playing_track
                and self.current_playing_track["path"] == tr["path"]
            )
            row_bg = t["input"] if is_current else t["chip_bg"]
            title_color = SPOTIFY_GREEN if is_current else t["text_primary"]

            reorder_controls = []
            if is_manual_pl:
                reorder_controls.extend(
                    [
                        self._sem_foco(
                            ft.Container(
                                content=ft.Icon(ft.Icons.ARROW_UPWARD_ROUNDED, size=16),
                                padding=4,
                                border_radius=12,
                                opacity=0.35 if idx == 0 else 1.0,
                            ),
                            on_click=lambda e, track=tr, pl=current_pl_name: self._move_track_order(
                                pl, track, -1
                            ),
                            tooltip="Mover para cima na playlist",
                            disabled=(idx == 0),
                        ),
                        self._sem_foco(
                            ft.Container(
                                content=ft.Icon(ft.Icons.ARROW_DOWNWARD_ROUNDED, size=16),
                                padding=4,
                                border_radius=12,
                                opacity=0.35 if idx == len(tracks) - 1 else 1.0,
                            ),
                            on_click=lambda e, track=tr, pl=current_pl_name: self._move_track_order(
                                pl, track, 1
                            ),
                            tooltip="Mover para baixo na playlist",
                            disabled=(idx == len(tracks) - 1),
                        ),
                    ]
                )

            # Botão de 3 pontos sem foco (GestureDetector -> AlertDialog)
            btn_more = self._sem_foco(
                ft.Container(
                    content=ft.Icon(
                        ft.Icons.MORE_VERT_ROUNDED, size=18, color=t["text_muted"]
                    ),
                    padding=6,
                    border_radius=16,
                ),
                on_click=lambda e, track=tr, icp=in_custom_pl, cpl=current_pl_name: self._open_track_options_menu(
                    track, icp, cpl
                ),
                tooltip="Opções da música",
            )

            item_tile = ft.Container(
                bgcolor=row_bg,
                padding=ft.Padding.symmetric(horizontal=14, vertical=8),
                border_radius=10,
                on_click=lambda e, track=tr: self.page.run_task(self._play_track, track),
                content=ft.Row(
                    controls=[
                        ft.Icon(
                            ft.Icons.EQUALIZER_ROUNDED
                            if is_current
                            else ft.Icons.PLAY_ARROW_ROUNDED,
                            color=SPOTIFY_GREEN,
                            size=22,
                        ),
                        ft.Column(
                            controls=[
                                ft.Text(
                                    tr["title"],
                                    size=13,
                                    weight=ft.FontWeight.BOLD,
                                    color=title_color,
                                    max_lines=1,
                                    overflow=ft.TextOverflow.ELLIPSIS,
                                ),
                                ft.Text(
                                    f"{tr['artist']}  •  {tr['genre']}  •  Pasta: {tr['folder']}",
                                    size=11,
                                    color=t["text_muted"],
                                    max_lines=1,
                                    overflow=ft.TextOverflow.ELLIPSIS,
                                ),
                            ],
                            spacing=2,
                            expand=True,
                        ),
                        *reorder_controls,
                        ft.Icon(
                            ft.Icons.LYRICS_ROUNDED,
                            size=15,
                            color=SPOTIFY_GREEN if tr["has_lrc"] else ft.Colors.TRANSPARENT,
                            tooltip="Possui letra sincronizada (.lrc)" if tr["has_lrc"] else "",
                        ),
                        ft.Container(
                            bgcolor=t["card"],
                            padding=ft.Padding.symmetric(horizontal=8, vertical=3),
                            border_radius=6,
                            content=ft.Text(
                                tr["ext"],
                                size=10,
                                weight=ft.FontWeight.BOLD,
                                color=t["text_muted"],
                            ),
                        ),
                        ft.Text(
                            tr["duration"],
                            size=12,
                            color=t["text_muted"],
                            width=42,
                            text_align=ft.TextAlign.RIGHT,
                        ),
                        btn_more,
                    ],
                    spacing=8,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
            )
            self.tracks_list_view.controls.append(item_tile)

        self.page.update()

    # ================= REPRODUÇÃO, LETRAS & TIMERS =================
    async def _play_track(
        self,
        track: dict,
        start_ms: int = 0,
        add_to_history: bool = True,
        clear_forward: bool = True,
    ):
        if clear_forward:
            self._forward_history.clear()

        if (
            add_to_history
            and self.current_playing_track
            and os.path.abspath(self.current_playing_track["path"]) != os.path.abspath(track["path"])
        ):
            prev_path = os.path.abspath(self.current_playing_track["path"])
            if not self._play_history or self._play_history[-1] != prev_path:
                self._play_history.append(prev_path)
                if len(self._play_history) > 50:
                    self._play_history.pop(0)

        self.current_playing_track = track
        self._track_completed = False
        self.player_title_text.value = track["title"]
        self.player_artist_text.value = track["artist"]
        self._set_player_controls_disabled(False)
        self.icon_play_pause.icon = ft.Icons.PAUSE_CIRCLE_FILLED_ROUNDED
        self._update_progress_visual(0)
        self.pending_seek_ms = start_ms
        self._last_ui_tick = 0.0

        save_config(
            {
                "last_track_path": os.path.abspath(track["path"]),
                "last_track_pos_ms": start_ms,
            }
        )

        self.current_lyrics = parse_lrc_file(track.get("lrc_path", ""))
        self.active_lyric_idx = -1
        self._render_lyrics_lines()

        capa_b64 = get_track_cover(track["path"])
        if capa_b64:
            self.player_cover_img.src = f"data:image/jpeg;base64,{capa_b64}"
            self.player_cover_img.visible = True
            self.player_cover_placeholder.visible = False
        else:
            self.player_cover_img.src = self._empty_pixel
            self.player_cover_img.visible = False
            self.player_cover_placeholder.visible = True

        try:
            self.audio_player.src = os.path.abspath(track["path"])
            self.page.update()
            await self.audio_player.play()
            if start_ms > 0:
                await self.audio_player.seek(ft.Duration(milliseconds=start_ms))
            self.is_playing = True
            if self.smtc:
                self.smtc.atualizar_musica(track["title"], track["artist"], True)
            self.icon_play_pause.update()
        except RuntimeError:
            self.is_playing = False
            return

        self._render_library_list(self.visible_tracks)

    def _toggle_lyrics_panel(self, e=None):
        t = self.themes[self._get_theme()]
        self.lyrics_visible = not self.lyrics_visible
        self.lyrics_panel.visible = self.lyrics_visible
        self.icon_lyrics.color = SPOTIFY_GREEN if self.lyrics_visible else t["text_muted"]

        if self.lyrics_visible and self.current_playing_track and not self.current_lyrics:
            lrc_path = self.current_playing_track.get("lrc_path") or (
                os.path.splitext(self.current_playing_track["path"])[0] + ".lrc"
            )
            if os.path.exists(lrc_path):
                self.current_lyrics = parse_lrc_file(lrc_path)
                self.active_lyric_idx = -1

        self._render_lyrics_lines()
        self.page.update()

    def _render_lyrics_lines(self):
        if not self.lyrics_visible:
            return
        t = self.themes[self._get_theme()]
        self.lyrics_list_view.controls.clear()

        track = self.current_playing_track
        lrc_path = track.get("lrc_path", "") if track else ""
        try:
            self.lyrics_panel.update()
        except Exception:
            pass

        tem_letra = bool(self.current_lyrics) and not self.is_generating_whisper
        self.btn_edit_current_lrc.visible = tem_letra
        self.btn_delete_current_lrc.visible = tem_letra

        if self.is_generating_whisper:
            self.lyrics_list_view.controls.append(
                ft.Container(
                    expand=True,
                    alignment=ft.Alignment(0, 0),
                    padding=ft.Padding.only(top=40),
                    content=ft.Column(
                        controls=[
                            ft.ProgressRing(color=SPOTIFY_GREEN, width=32, height=32),
                            ft.Text(
                                self.whisper_status_msg or "Processando com Whisper IA...",
                                size=12,
                                color=SPOTIFY_GREEN,
                                text_align=ft.TextAlign.CENTER,
                            ),
                        ],
                        horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                        alignment=ft.MainAxisAlignment.CENTER,
                        spacing=12,
                    ),
                )
            )
            try:
                self.lyrics_panel.update()
            except Exception:
                pass
            return

        if not self.current_lyrics:
            controls_empty = [
                ft.Text(
                    "Nenhuma letra sincronizada (.lrc) encontrada para esta música.",
                    size=12,
                    color=t["text_muted"],
                )
            ]
            if track:
                controls_empty.append(
                    ft.Button(
                        content="Gerar Letra com IA (Whisper)",
                        icon=ft.Icons.AUTO_FIX_HIGH_ROUNDED,
                        style=ft.ButtonStyle(bgcolor=SPOTIFY_GREEN, color="#000000"),
                        on_click=lambda _: self._open_whisper_model_dialog(track),
                    )
                )
            self.lyrics_list_view.controls.append(
                ft.Column(controls=controls_empty, spacing=12)
            )
            return

        for idx, (_, linha) in enumerate(self.current_lyrics):
            destaque = idx == self.active_lyric_idx
            self.lyrics_list_view.controls.append(
                ft.Text(
                    linha,
                    size=14 if destaque else 12,
                    weight=ft.FontWeight.BOLD if destaque else ft.FontWeight.NORMAL,
                    color=SPOTIFY_GREEN if destaque else t["text_muted"],
                )
            )

        try:
            self.lyrics_panel.update()
        except Exception:
            pass

    def _get_current_track_index(self) -> int:
        if not self.current_playing_track or not self.visible_tracks:
            return -1
        for i, tr in enumerate(self.visible_tracks):
            if tr["path"] == self.current_playing_track["path"]:
                return i
        return -1

    async def _on_prev_track_click(self, e):
        if not self.visible_tracks:
            return

        if self.shuffle_enabled and self._play_history:
            while self._play_history:
                prev_path = self._play_history.pop()
                encontrada = next(
                    (tr for tr in self.all_tracks if os.path.abspath(tr["path"]) == prev_path),
                    None,
                )
                if encontrada:
                    if self.current_playing_track:
                        cur_path = os.path.abspath(self.current_playing_track["path"])
                        if not self._forward_history or self._forward_history[-1] != cur_path:
                            self._forward_history.append(cur_path)
                    await self._play_track(encontrada, add_to_history=False, clear_forward=False)
                    return

        idx = self._get_current_track_index()
        prev_idx = (idx - 1) % len(self.visible_tracks) if idx >= 0 else 0
        await self._play_track(self.visible_tracks[prev_idx], add_to_history=False, clear_forward=False)

    async def _on_next_track_click(self, e):
        if not self.visible_tracks:
            return

        # Se voltou antes, avança de volta para a exata música em que estava
        if self.shuffle_enabled and self._forward_history:
            while self._forward_history:
                next_path = self._forward_history.pop()
                encontrada = next(
                    (tr for tr in self.all_tracks if os.path.abspath(tr["path"]) == next_path),
                    None,
                )
                if encontrada:
                    await self._play_track(encontrada, add_to_history=True, clear_forward=False)
                    return

        if self.shuffle_enabled and len(self.visible_tracks) > 1:
            candidatos = [
                tr
                for tr in self.visible_tracks
                if not self.current_playing_track
                or tr["path"] != self.current_playing_track["path"]
            ]
            await self._play_track(random.choice(candidatos))
            return

        idx = self._get_current_track_index()
        next_idx = (idx + 1) % len(self.visible_tracks) if idx >= 0 else 0
        await self._play_track(self.visible_tracks[next_idx])

    def _on_toggle_shuffle(self, e):
        t = self.themes[self._get_theme()]
        self.shuffle_enabled = not self.shuffle_enabled
        save_config({"shuffle_enabled": self.shuffle_enabled})
        self.icon_shuffle.color = SPOTIFY_GREEN if self.shuffle_enabled else t["text_muted"]
        self.page.update()

    def _on_toggle_repeat(self, e):
        t = self.themes[self._get_theme()]
        if self.repeat_mode == "off":
            self.repeat_mode = "all"
            self.icon_repeat.icon = ft.Icons.REPEAT_ROUNDED
            self.icon_repeat.color = SPOTIFY_GREEN
        elif self.repeat_mode == "all":
            self.repeat_mode = "one"
            self.icon_repeat.icon = ft.Icons.REPEAT_ONE_ROUNDED
            self.icon_repeat.color = SPOTIFY_GREEN
        else:
            self.repeat_mode = "off"
            self.icon_repeat.icon = ft.Icons.REPEAT_ROUNDED
            self.icon_repeat.color = t["text_muted"]
        save_config({"repeat_mode": self.repeat_mode})
        self.page.update()

    def _on_toggle_mute(self, e):
        self.is_muted = not self.is_muted
        if self.is_muted:
            self.audio_player.volume = 0.0
            self.icon_mute.icon = ft.Icons.VOLUME_OFF_ROUNDED
            self._update_volume_visual(0.0)
        else:
            vol = self.volume_level if self.volume_level > 0 else 0.8
            self.audio_player.volume = vol
            self.icon_mute.icon = ft.Icons.VOLUME_UP_ROUNDED
            self._update_volume_visual(vol)
        self.page.update()

    async def _on_play_pause_click(self, e):
        if not self.current_playing_track:
            if self.visible_tracks:
                await self._play_track(self.visible_tracks[0])
            return

        try:
            if self.is_playing:
                await self.audio_player.pause()
                self.is_playing = False
                self.icon_play_pause.icon = ft.Icons.PLAY_CIRCLE_FILLED_ROUNDED
                save_config({"last_track_pos_ms": self.current_position_ms})
                if self.smtc:
                    self.smtc.atualizar_status(False)
                self.icon_play_pause.update()
            elif self._track_completed:
                start = self.pending_seek_ms if self.pending_seek_ms > 0 else 0
                await self._play_track(self.current_playing_track, start_ms=start)
                return
            else:
                if self.pending_seek_ms > 0:
                    seek_target = self.pending_seek_ms
                    self.pending_seek_ms = 0
                    await self.audio_player.play()
                    await self.audio_player.seek(ft.Duration(milliseconds=seek_target))
                else:
                    await self.audio_player.resume()
                self.is_playing = True
                self.icon_play_pause.icon = ft.Icons.PAUSE_CIRCLE_FILLED_ROUNDED
                if self.smtc:
                    self.smtc.atualizar_status(True)
                self.icon_play_pause.update()
            self.page.update()
        except RuntimeError:
            pass

    def _on_audio_duration_change(self, e):
        if e.duration is not None:
            self.current_duration_ms = (
                e.duration
                if isinstance(e.duration, int)
                else getattr(e.duration, "in_milliseconds", 0)
            )

    def _on_audio_position_change(self, e):
        if getattr(self, "_is_seeking", False):
            return

        if not self.is_playing and self.pending_seek_ms > 0:
            return

        agora = time.monotonic()
        if agora - self._last_ui_tick < 0.8:
            return
        self._last_ui_tick = agora

        # Verifica Sleep Timer por minutos
        if self.sleep_deadline is not None:
            restante = self.sleep_deadline - agora
            if restante <= 0:
                self._set_sleep_timer(0)
                self.page.run_task(self._on_play_pause_click, None)
                return
            mins_rest = max(1, int((restante + 59) // 60))
            self.sleep_badge_text.value = f"{mins_rest}m"

        if self.current_duration_ms > 0 and e.position is not None:
            pos_ms = (
                e.position
                if isinstance(e.position, int)
                else getattr(e.position, "in_milliseconds", 0)
            )
            self.current_position_ms = pos_ms
            pct = min(100.0, max(0.0, (pos_ms / self.current_duration_ms) * 100.0))
            self._update_progress_visual(pct)

            cur_s = pos_ms // 1000
            tot_s = self.current_duration_ms // 1000
            self.player_time_text.value = (
                f"{cur_s // 60:02d}:{cur_s % 60:02d} / {tot_s // 60:02d}:{tot_s % 60:02d}"
            )

            if agora - self._last_pos_save_tick >= 5.0:
                self._last_pos_save_tick = agora
                save_config({"last_track_pos_ms": pos_ms})

            if self.lyrics_visible and self.current_lyrics:
                novo_idx = -1
                for i, (ms_linha, _) in enumerate(self.current_lyrics):
                    if pos_ms >= ms_linha:
                        novo_idx = i
                    else:
                        break
                if novo_idx != self.active_lyric_idx:
                    self.active_lyric_idx = novo_idx
                    self._render_lyrics_lines()

            try:
                self.page.update()
            except RuntimeError:
                pass

    def _on_audio_state_change(self, e):
        if str(e.state).lower().endswith("completed"):
            save_config({"last_track_pos_ms": 0})
            self._track_completed = True

            if self.sleep_stop_after_track:
                self._set_sleep_timer(0)
                self.is_playing = False
                self.current_position_ms = 0
                self.pending_seek_ms = 0
                self.icon_play_pause.icon = ft.Icons.PLAY_CIRCLE_FILLED_ROUNDED
                self._update_progress_visual(0)
                tot_s = self.current_duration_ms // 1000
                self.player_time_text.value = f"00:00 / {tot_s // 60:02d}:{tot_s % 60:02d}"
                if self.smtc:
                    self.smtc.atualizar_status(False)
                try:
                    self.page.update()
                except RuntimeError:
                    pass
                return

            if self.repeat_mode == "one" and self.current_playing_track:
                self.page.run_task(self._play_track, self.current_playing_track)
                return

            if self.shuffle_enabled and len(self.visible_tracks) > 1:
                self.page.run_task(self._on_next_track_click, None)
                return

            if self.visible_tracks:
                idx = self._get_current_track_index()
                if idx >= 0 and idx + 1 < len(self.visible_tracks):
                    self.page.run_task(self._play_track, self.visible_tracks[idx + 1])
                    return
                elif self.repeat_mode == "all" and len(self.visible_tracks) > 0:
                    self.page.run_task(self._play_track, self.visible_tracks[0])
                    return

            self.is_playing = False
            self.icon_play_pause.icon = ft.Icons.PLAY_CIRCLE_FILLED_ROUNDED
            self._update_progress_visual(0)
            if self.smtc:
                self.smtc.atualizar_status(False)
            try:
                self.page.update()
            except RuntimeError:
                pass