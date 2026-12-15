import os
import flet as ft
import flet_audio as fta
from services.downloader import DownloadService
from utils.config_manager import load_config, save_config
from views.downloader_view import DownloaderView
from views.library_view import LibraryView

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
            self.library_module.refresh_library()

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

        self.btn_tab_downloader = ft.Button(
            content="Downloader",
            icon=ft.Icons.DOWNLOAD_ROUNDED,
            style=ft.ButtonStyle(
                bgcolor=SPOTIFY_GREEN,
                color="#000000",
                padding=ft.Padding.symmetric(horizontal=18, vertical=10),
                shape=ft.RoundedRectangleBorder(radius=20),
                text_style=ft.TextStyle(weight=ft.FontWeight.BOLD, size=13),
            ),
            on_click=lambda _: self._switch_tab("downloader"),
        )

        self.btn_tab_library = ft.Button(
            content="Minha Biblioteca",
            icon=ft.Icons.LIBRARY_MUSIC_ROUNDED,
            style=ft.ButtonStyle(
                bgcolor=t["nav_inactive"],
                color=t["text_primary"],
                padding=ft.Padding.symmetric(horizontal=18, vertical=10),
                shape=ft.RoundedRectangleBorder(radius=20),
                text_style=ft.TextStyle(weight=ft.FontWeight.BOLD, size=13),
            ),
            on_click=lambda _: self._switch_tab("library"),
        )

        self.theme_btn = ft.IconButton(
            icon=(
                ft.Icons.LIGHT_MODE_ROUNDED
                if self.current_theme == "dark"
                else ft.Icons.DARK_MODE_ROUNDED
            ),
            icon_color=t["text_primary"],
            bgcolor=t["card"],
            icon_size=18,
            tooltip="Alternar tema Claro / Escuro",
            on_click=self._toggle_theme,
        )

        self.btn_fullscreen = ft.IconButton(
            icon=ft.Icons.FULLSCREEN_ROUNDED,
            icon_color=t["text_primary"],
            bgcolor=t["card"],
            icon_size=18,
            tooltip="Tela Cheia (Atalho: F11)",
            on_click=self._toggle_fullscreen,
        )

        self.btn_win_min = ft.IconButton(
            icon=ft.Icons.MINIMIZE_ROUNDED,
            icon_color=t["text_muted"],
            icon_size=16,
            tooltip="Minimizar",
            on_click=self._minimize_window,
        )

        self.btn_win_max = ft.IconButton(
            icon=ft.Icons.CROP_SQUARE_ROUNDED,
            icon_color=t["text_muted"],
            icon_size=15,
            tooltip="Maximizar / Restaurar",
            on_click=self._maximize_window,
        )

        self.btn_win_close = ft.IconButton(
            icon=ft.Icons.CLOSE_ROUNDED,
            icon_color=t["text_muted"],
            hover_color=ft.Colors.RED_600,
            icon_size=17,
            tooltip="Fechar MusicFy",
            on_click=self._close_window,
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
        save_config({"last_tab": tab_name})
        t = THEMES[self.current_theme]
        is_dl = tab_name == "downloader"

        self.downloader_module.container.visible = is_dl
        self.library_module.container.visible = not is_dl

        self.btn_tab_downloader.style = ft.ButtonStyle(
            bgcolor=SPOTIFY_GREEN if is_dl else t["nav_inactive"],
            color="#000000" if is_dl else t["text_primary"],
            padding=ft.Padding.symmetric(horizontal=18, vertical=10),
            shape=ft.RoundedRectangleBorder(radius=20),
            text_style=ft.TextStyle(weight=ft.FontWeight.BOLD, size=13),
        )
        self.btn_tab_library.style = ft.ButtonStyle(
            bgcolor=SPOTIFY_GREEN if not is_dl else t["nav_inactive"],
            color="#000000" if not is_dl else t["text_primary"],
            padding=ft.Padding.symmetric(horizontal=18, vertical=10),
            shape=ft.RoundedRectangleBorder(radius=20),
            text_style=ft.TextStyle(weight=ft.FontWeight.BOLD, size=13),
        )

        if not is_dl:
            self.library_module.refresh_library()
        else:
            self.page.update()

    def _toggle_theme(self, e):
        self.current_theme = "light" if self.current_theme == "dark" else "dark"
        self.config = save_config({"theme": self.current_theme})

        t = THEMES[self.current_theme]
        self.page.theme_mode = t["mode"]
        self.page.bgcolor = t["bg"]

        self.title_text.color = t["text_primary"]
        self.subtitle_text.color = t["text_muted"]
        self.theme_btn.icon = (
            ft.Icons.LIGHT_MODE_ROUNDED
            if self.current_theme == "dark"
            else ft.Icons.DARK_MODE_ROUNDED
        )
        self.theme_btn.icon_color = t["text_primary"]
        self.theme_btn.bgcolor = t["card"]
        self.btn_fullscreen.icon_color = t["text_primary"]
        self.btn_fullscreen.bgcolor = t["card"]
        self.btn_win_min.icon_color = t["text_muted"]
        self.btn_win_max.icon_color = t["text_muted"]
        self.btn_win_close.icon_color = t["text_muted"]

        self.downloader_module.apply_theme(t)
        self.library_module.apply_theme(t)
        self._switch_tab(self.current_tab)