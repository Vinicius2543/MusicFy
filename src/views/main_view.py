import ctypes
import os
import threading
import time
import flet as ft
import flet_audio as fta
from services.downloader import DownloadService
from utils.config_manager import load_config, save_config
from views.downloader_view import DownloaderView
from views.library_view import LibraryView
from services.smtc_service import SMTCService
import inspect

SPOTIFY_GREEN = "#1DB954"

THEMES = {
    "dark": {
        "mode": ft.ThemeMode.DARK,
        "bg": "#121212",
        "card": "#181818",
        "input": "#282828",
        "text_primary": "#FFFFFF",
        "text_muted": "#B3B3B3",
        "terminal_bg": "#0A0A0A",
        "terminal_border": "#2A2A2A",
        "terminal_text": "#1DB954",
        "progress_bg": "#282828",
        "nav_inactive": "#242424",
        "chip_bg": "#222222",
        "player_bg": "#181818",
    },
    "light": {
        "mode": ft.ThemeMode.LIGHT,
        "bg": "#F4F6F8",
        "card": "#FFFFFF",
        "input": "#EAECEF",
        "text_primary": "#121212",
        "text_muted": "#5E646E",
        "terminal_bg": "#F8F9FA",
        "terminal_border": "#D1D5DB",
        "terminal_text": "#15803D",
        "progress_bg": "#E5E7EB",
        "nav_inactive": "#E5E7EB",
        "chip_bg": "#E5E7EB",
        "player_bg": "#FFFFFF",
    },
}


class MusicFyApp:

    def __init__(self, page: ft.Page):
        self.page = page
        self.config = load_config()
        self.current_theme = self.config.get("theme", "dark")
        self.current_tab = self.config.get("last_tab", "downloader")
        self._media_listener_ativo = False

        self.download_service = DownloadService(
            output_path=self.config.get("output_path")
        )
        self.folder_picker = ft.FilePicker()
        self.audio_player = fta.Audio()

        self.downloader_module = DownloaderView(
            page=self.page,
            download_service=self.download_service,
            folder_picker=self.folder_picker,
            config=self.config,
            themes=THEMES,
            get_theme_fn=lambda: self.current_theme,
            on_download_finished_callback=self._on_downloads_updated,
        )

        self.library_module = LibraryView(
            page=self.page,
            audio_player=self.audio_player,
            folder_picker=self.folder_picker,
            config=self.config,
            themes=THEMES,
            get_theme_fn=lambda: self.current_theme,
            get_output_path_fn=lambda: self.downloader_module.path_input.value,
        )

    def _on_downloads_updated(self):
        if self.current_tab == "library":
            self.library_module.refresh_library(force=True)

    def build(self):
        self.page.title = "MusicFy — Spotify & YouTube Downloader"
        self.page.window.width = 1040
        self.page.window.height = 760
        self.page.window.min_width = 960
        self.page.window.min_height = 660
        self.page.window.title_bar_hidden = True
        self.page.window.title_bar_buttons_hidden = True
        self.page.padding = ft.Padding.symmetric(horizontal=22, vertical=14)
        self.page.theme_mode = THEMES[self.current_theme]["mode"]
        self.page.bgcolor = THEMES[self.current_theme]["bg"]
        self.page.theme = ft.Theme(
            color_scheme_seed=SPOTIFY_GREEN,
            font_family="Segoe UI",
        )

        self.page.services.extend([self.folder_picker, self.audio_player])

        # Delega os eventos de teclado globais (F11 + atalhos do player)
        self.page.on_keyboard_event = self._on_global_keyboard

        t = THEMES[self.current_theme]

        # ================= HELPER SEM FOCO (SÓ MOUSE) =================
        # ================= HELPER SEM FOCO (SÓ MOUSE) =================
        def sem_foco(widget, on_click, tooltip=None):
            if tooltip:
                widget.tooltip = tooltip
            return ft.GestureDetector(
                mouse_cursor=ft.MouseCursor.CLICK,
                on_tap=on_click,
                content=widget,
            )

        # ================= LOGO CUSTOMIZADA + CABEÇALHO =================
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        logo_file = os.path.join(base_dir, "assets", "icon.png")

        if os.path.exists(logo_file):
            logo_widget = ft.Image(
                src="icon.png",
                width=42,
                height=42,
                border_radius=10,
                fit=ft.BoxFit.CONTAIN,
            )
        else:
            logo_widget = ft.Container(
                content=ft.Icon(ft.Icons.GRAPHIC_EQ_ROUNDED, color="#000000", size=24),
                bgcolor=SPOTIFY_GREEN,
                width=42,
                height=42,
                border_radius=10,
                alignment=ft.Alignment(0, 0),
            )

        self.title_text = ft.Text(
            "MusicFy",
            size=20,
            weight=ft.FontWeight.BOLD,
            color=t["text_primary"],
        )
        self.subtitle_text = ft.Text(
            "Downloader & Biblioteca Musical",
            size=11,
            color=t["text_muted"],
            max_lines=1,
            overflow=ft.TextOverflow.ELLIPSIS,
        )

        # Containers visuais (guardados em self para mudar cor no _switch_tab / _toggle_theme)
        self.tab_downloader_box = ft.Container(
            content=ft.Row(
                controls=[
                    ft.Icon(ft.Icons.DOWNLOAD_ROUNDED, color="#000000", size=18),
                    ft.Text("Downloader", color="#000000", weight=ft.FontWeight.BOLD, size=13),
                ],
                spacing=6,
                tight=True,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            bgcolor=SPOTIFY_GREEN,
            padding=ft.Padding.symmetric(horizontal=18, vertical=10),
            border_radius=20,
            animate=ft.Animation(200, ft.AnimationCurve.EASE_IN_OUT),
        )

        self.tab_library_box = ft.Container(
            content=ft.Row(
                controls=[
                    ft.Icon(ft.Icons.LIBRARY_MUSIC_ROUNDED, color=t["text_primary"], size=18),
                    ft.Text("Minha Biblioteca", color=t["text_primary"], weight=ft.FontWeight.BOLD, size=13),
                ],
                spacing=6,
                tight=True,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            bgcolor=t["nav_inactive"],
            padding=ft.Padding.symmetric(horizontal=18, vertical=10),
            border_radius=20,
            animate=ft.Animation(200, ft.AnimationCurve.EASE_IN_OUT),
        )
        self.btn_tab_downloader = sem_foco(
            self.tab_downloader_box,
            on_click=lambda _: self._switch_tab("downloader"),
        )

        self.tab_library_box = ft.Container(
            content=ft.Row(
                controls=[
                    ft.Icon(ft.Icons.LIBRARY_MUSIC_ROUNDED, color=t["text_primary"], size=18),
                    ft.Text("Minha Biblioteca", color=t["text_primary"], weight=ft.FontWeight.BOLD, size=13),
                ],
                spacing=6,
                tight=True,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            bgcolor=t["nav_inactive"],
            padding=ft.Padding.symmetric(horizontal=18, vertical=10),
            border_radius=20,
        )
        self.btn_tab_library = sem_foco(
            self.tab_library_box,
            on_click=lambda _: self._switch_tab("library"),
        )

        self.theme_icon = ft.Icon(
            ft.Icons.LIGHT_MODE_ROUNDED
            if self.current_theme == "dark"
            else ft.Icons.DARK_MODE_ROUNDED,
            color=t["text_primary"],
            size=18,
        )
        self.theme_btn_box = ft.Container(
            content=self.theme_icon,
            bgcolor=t["card"],
            padding=8,
            border_radius=20,
        )
        self.theme_btn = sem_foco(
            self.theme_btn_box,
            on_click=self._toggle_theme,
            tooltip="Alternar tema Claro / Escuro",
        )

        self.fullscreen_icon = ft.Icon(
            ft.Icons.FULLSCREEN_ROUNDED, color=t["text_primary"], size=18
        )
        self.btn_fullscreen_box = ft.Container(
            content=self.fullscreen_icon,
            bgcolor=t["card"],
            padding=8,
            border_radius=20,
        )
        self.btn_fullscreen = sem_foco(
            self.btn_fullscreen_box,
            on_click=self._toggle_fullscreen,
            tooltip="Tela Cheia (Atalho: F11)",
        )

        self.win_min_icon = ft.Icon(
            ft.Icons.MINIMIZE_ROUNDED, color=t["text_muted"], size=16
        )
        self.btn_win_min = sem_foco(
            ft.Container(content=self.win_min_icon, padding=8, border_radius=20),
            on_click=self._minimize_window,
            tooltip="Minimizar",
        )

        self.win_max_icon = ft.Icon(
            ft.Icons.CROP_SQUARE_ROUNDED, color=t["text_muted"], size=15
        )
        self.btn_win_max = sem_foco(
            ft.Container(content=self.win_max_icon, padding=8, border_radius=20),
            on_click=self._maximize_window,
            tooltip="Maximizar / Restaurar",
        )

        self.win_close_icon = ft.Icon(
            ft.Icons.CLOSE_ROUNDED, color=t["text_muted"], size=18
        )
        self.btn_win_close = sem_foco(
            ft.Container(content=self.win_close_icon, padding=8, border_radius=20),
            on_click=self._close_window,
            tooltip="Fechar",
        )

        drag_area = ft.WindowDragArea(
            expand=True,
            content=ft.Row(
                controls=[
                    logo_widget,
                    ft.Column(
                        controls=[self.title_text, self.subtitle_text],
                        spacing=1,
                    ),
                    ft.Container(width=14),
                    self.btn_tab_downloader,
                    self.btn_tab_library,
                    ft.Container(expand=True),
                ],
                spacing=8,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )

        header = ft.Row(
            controls=[
                drag_area,
                self.theme_btn,
                self.btn_fullscreen,
                ft.Container(width=6),
                self.btn_win_min,
                self.btn_win_max,
                self.btn_win_close,
            ],
            spacing=4,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )

        downloader_container = self.downloader_module.build()
        library_container = self.library_module.build()

        self.page.add(header, downloader_container, library_container)
        self._switch_tab(self.current_tab)

        # ================= SMTC (CONTROLE PELO FONE) =================
        self.smtc = SMTCService(
            on_play=lambda: self._acionar_acao_player(("_on_play_pause_click", "_toggle_play", "_on_play_pause", "toggle_play")),
            on_pause=lambda: self._acionar_acao_player(("_on_play_pause_click", "_toggle_play", "_on_play_pause", "toggle_play")),
            on_next=lambda: self._acionar_acao_player(("_on_next_track_click", "_next_track", "_on_next_track", "next_track")),
            on_prev=lambda: self._acionar_acao_player(("_on_prev_track_click", "_prev_track", "_on_prev_track", "prev_track")),
        )
        self.library_module.smtc = self.smtc
        self.smtc.iniciar()

    # ================= COMANDOS DE FONE DE OUVIDO (WINDOWS) =================
    def _acionar_acao_player(self, nomes_metodos: tuple):
        for nome in nomes_metodos:
            func = getattr(self.library_module, nome, None)
            if callable(func):
                if inspect.iscoroutinefunction(func):
                    self.page.run_task(func, None)
                else:
                    func(None)
                return


    # ================= CONTROLES DE JANELA & TELA CHEIA =================
    def _toggle_fullscreen(self, e=None):
        novo_estado = not bool(self.page.window.full_screen)
        self.page.window.full_screen = novo_estado
        self.btn_fullscreen.icon = (
            ft.Icons.FULLSCREEN_EXIT_ROUNDED
            if novo_estado
            else ft.Icons.FULLSCREEN_ROUNDED
        )
        self.page.update()

    def _minimize_window(self, e=None):
        self.page.window.minimized = True
        self.page.update()

    def _maximize_window(self, e=None):
        self.page.window.maximized = not bool(self.page.window.maximized)
        self.page.update()

    async def _close_window(self, e=None):
        self._media_listener_ativo = False
        if getattr(self, "_hook_id", None):
            try:
                ctypes.windll.user32.UnhookWindowsHookEx(self._hook_id)
            except Exception:
                pass
        await self.page.window.close()

    def _on_global_keyboard(self, e: ft.KeyboardEvent):
        key = (e.key or "").lower()
        if key == "f11":
            self._toggle_fullscreen()
            return
        if key == "escape" and self.page.window.full_screen:
            self._toggle_fullscreen()
            return
        # Encaminha os demais atalhos (Espaço, Setas, M, S, R) para a Biblioteca
        self.library_module._on_keyboard_shortcut(e)

    # ================= ABAS & TEMA =================
    def _switch_tab(self, tab_name: str):
        self.current_tab = tab_name
        t = THEMES[self.current_theme]
        is_downloader = tab_name == "downloader"

        # Atualiza visibilidade das telas
        self.downloader_module.container.visible = is_downloader
        self.library_module.container.visible = not is_downloader

        # Anima cor de fundo, ícone e texto das abas
        self.tab_downloader_box.bgcolor = SPOTIFY_GREEN if is_downloader else t["nav_inactive"]
        self.tab_downloader_box.content.controls[0].color = "#000000" if is_downloader else t["text_primary"]
        self.tab_downloader_box.content.controls[1].color = "#000000" if is_downloader else t["text_primary"]

        self.tab_library_box.bgcolor = SPOTIFY_GREEN if not is_downloader else t["nav_inactive"]
        self.tab_library_box.content.controls[0].color = "#000000" if not is_downloader else t["text_primary"]
        self.tab_library_box.content.controls[1].color = "#000000" if not is_downloader else t["text_primary"]

        if not is_downloader:
            self.library_module.refresh_library(force=False)

        self.page.update()

    def _toggle_theme(self, e):
        self.current_theme = "light" if self.current_theme == "dark" else "dark"
        self.config = save_config({"theme": self.current_theme})

        t = THEMES[self.current_theme]

        # Fundo e modo de tema da janela
        self.page.theme_mode = (
            ft.ThemeMode.DARK if self.current_theme == "dark" else ft.ThemeMode.LIGHT
        )
        self.page.bgcolor = t["bg"]

        # Textos do cabeçalho
        self.title_text.color = t["text_primary"]
        self.subtitle_text.color = t["text_muted"]

        # Botões das abas (Downloader / Minha Biblioteca)
        is_downloader = self.current_tab == "downloader"
        self.tab_downloader_box.bgcolor = SPOTIFY_GREEN if is_downloader else t["nav_inactive"]
        self.tab_downloader_box.content.controls[0].color = "#000000" if is_downloader else t["text_primary"]
        self.tab_downloader_box.content.controls[1].color = "#000000" if is_downloader else t["text_primary"]

        self.tab_library_box.bgcolor = SPOTIFY_GREEN if not is_downloader else t["nav_inactive"]
        self.tab_library_box.content.controls[0].color = "#000000" if not is_downloader else t["text_primary"]
        self.tab_library_box.content.controls[1].color = "#000000" if not is_downloader else t["text_primary"]

        # Tema Claro / Escuro
        self.theme_btn_box.bgcolor = t["card"]
        self.theme_icon.icon = (
            ft.Icons.LIGHT_MODE_ROUNDED
            if self.current_theme == "dark"
            else ft.Icons.DARK_MODE_ROUNDED
        )
        self.theme_icon.color = t["text_primary"]

        # Tela Cheia
        self.btn_fullscreen_box.bgcolor = t["card"]
        self.fullscreen_icon.color = t["text_primary"]

        # Ícones da janela (minimizar, maximizar, fechar)
        self.win_min_icon.color = t["text_muted"]
        self.win_max_icon.color = t["text_muted"]
        self.win_close_icon.color = t["text_muted"]

        # Aplica o tema nos módulos
        self.downloader_module.apply_theme(t)
        self.library_module.apply_theme(t)

        self.page.update()