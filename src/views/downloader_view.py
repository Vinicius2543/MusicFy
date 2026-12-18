import os
import threading
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse
import flet as ft
from services.downloader import (
    atualizar_ytdlp_externo,
    baixar_ffmpeg_externo,
    encontrar_ffmpeg,
    exportar_falhas_txt,
    resolver_pasta_segura,
)
from utils.config_manager import save_config

SPOTIFY_GREEN = "#1DB954"


class DownloaderView:

    def __init__(
        self,
        page: ft.Page,
        download_service,
        folder_picker: ft.FilePicker,
        config: dict,
        themes: dict,
        get_theme_fn,
        on_download_finished_callback=None,
    ):
        self.page = page
        self.download_service = download_service
        self.folder_picker = folder_picker
        self.config = config
        self.themes = themes
        self._get_theme = get_theme_fn
        self.on_download_finished_callback = on_download_finished_callback

        self.queue_items: list[dict] = []
        self.failed_urls_to_retry: list[str] = []
        self.last_failures: list[dict] = []

    def build(self) -> ft.Column:
        t = self.themes[self._get_theme()]

        pasta_inicial = resolver_pasta_segura(self.config.get("output_path"))

        self.url_input = ft.TextField(
            label="Link do Spotify ou YouTube",
            hint_text="Cole a URL e clique em '+' para enfileirar, ou baixe direto...",
            prefix_icon=ft.Icons.LINK,
            filled=True,
            fill_color=t["input"],
            border_color=ft.Colors.TRANSPARENT,
            focused_border_color=SPOTIFY_GREEN,
            border_radius=10,
            on_submit=self._on_add_to_queue,
            expand=True,
        )

        self.btn_add_queue = ft.IconButton(
            icon=ft.Icons.ADD_CIRCLE_ROUNDED,
            icon_color=SPOTIFY_GREEN,
            icon_size=28,
            tooltip="Adicionar link à fila de downloads",
            on_click=self._on_add_to_queue,
        )

        self.queue_column = ft.Column(spacing=6, visible=False)

        self.path_input = ft.TextField(
            label="Pasta de Destino",
            value=pasta_inicial,
            read_only=True,
            on_click=self._on_browse_click,
            prefix=ft.IconButton(
                icon=ft.Icons.FOLDER_OPEN_ROUNDED,
                icon_color=SPOTIFY_GREEN,
                tooltip="Escolher pasta no Explorer",
                on_click=self._on_browse_click,
            ),
            filled=True,
            fill_color=t["input"],
            border_color=ft.Colors.TRANSPARENT,
            focused_border_color=SPOTIFY_GREEN,
            border_radius=10,
            expand=True,
        )

        self.btn_open_folder = ft.IconButton(
            icon=ft.Icons.LAUNCH_ROUNDED,
            icon_color=t["text_muted"],
            tooltip="Abrir pasta de destino no Windows",
            on_click=self._on_open_folder_click,
        )

        self.format_selector = ft.Dropdown(
            label="Formato",
            value=self.config.get("audio_format", "mp3"),
            width=240,
            filled=True,
            fill_color=t["input"],
            bgcolor=t["card"],
            border_color=ft.Colors.TRANSPARENT,
            focused_border_color=SPOTIFY_GREEN,
            border_radius=10,
            on_select=self._on_settings_changed,
            options=[
                ft.dropdown.Option(key="mp3", text="MP3 — Compatível"),
                ft.dropdown.Option(key="m4a", text="M4A — Original (AAC)"),
            ],
        )

        self.bitrate_selector = ft.Dropdown(
            label="Qualidade",
            value=self.config.get("bitrate", "320k"),
            width=165,
            filled=True,
            fill_color=t["input"],
            bgcolor=t["card"],
            border_color=ft.Colors.TRANSPARENT,
            focused_border_color=SPOTIFY_GREEN,
            border_radius=10,
            on_select=self._on_settings_changed,
            options=[
                ft.dropdown.Option(key="128k", text="128 kbps (Leve)"),
                ft.dropdown.Option(key="192k", text="192 kbps (Boa)"),
                ft.dropdown.Option(key="320k", text="320 kbps (Máxima)"),
            ],
        )

        self.chk_subfolder = ft.Checkbox(
            label="Criar subpasta para playlists/álbuns",
            value=self.config.get("use_playlist_subfolder", True),
            active_color=SPOTIFY_GREEN,
            on_change=self._on_settings_changed,
        )

        self.chk_lrc = ft.Checkbox(
            label="Baixar letras sincronizadas (.lrc)",
            value=self.config.get("generate_lrc", False),
            active_color=SPOTIFY_GREEN,
            on_change=self._on_settings_changed,
        )

        self.chk_normalize = ft.Checkbox(
            label="Normalizar volume (Loudness)",
            value=self.config.get("normalize_audio", False),
            active_color=SPOTIFY_GREEN,
            on_change=self._on_settings_changed,
        )

        self.btn_download = ft.Button(
            content="Iniciar Downloads",
            icon=ft.Icons.DOWNLOAD_ROUNDED,
            style=ft.ButtonStyle(
                bgcolor=SPOTIFY_GREEN,
                color="#000000",
                padding=ft.Padding.symmetric(horizontal=24, vertical=18),
                shape=ft.RoundedRectangleBorder(radius=25),
                text_style=ft.TextStyle(weight=ft.FontWeight.BOLD, size=14),
            ),
            on_click=self._on_download_click,
        )

        self.btn_cancel = ft.OutlinedButton(
            content="Cancelar",
            icon=ft.Icons.STOP_ROUNDED,
            visible=False,
            style=ft.ButtonStyle(
                color=ft.Colors.RED_400,
                side=ft.BorderSide(1, ft.Colors.RED_400),
                padding=ft.Padding.symmetric(horizontal=20, vertical=18),
                shape=ft.RoundedRectangleBorder(radius=25),
            ),
            on_click=self._on_cancel_click,
        )

        self.btn_clear_queue = ft.TextButton(
            content="Limpar Fila",
            icon=ft.Icons.DELETE_SWEEP_ROUNDED,
            visible=False,
            on_click=self._on_clear_queue,
        )

        self.btn_update_engines = ft.TextButton(
            content="Atualizar Motores",
            icon=ft.Icons.SYSTEM_UPDATE_ALT_ROUNDED,
            tooltip="Baixar/atualizar yt-dlp.exe e verificar FFmpeg",
            on_click=self._on_update_engines_click,
        )

        self.progress_ring = ft.ProgressRing(
            visible=False,
            width=22,
            height=22,
            color=SPOTIFY_GREEN,
            stroke_width=3,
        )

        self.progress_status = ft.Text(
            value="",
            size=13,
            color=SPOTIFY_GREEN,
            weight=ft.FontWeight.W_600,
            visible=False,
        )

        self.progress_bar = ft.ProgressBar(
            value=None,
            visible=False,
            color=SPOTIFY_GREEN,
            bgcolor=t["progress_bg"],
            border_radius=6,
            height=6,
        )

        self.stat_baixadas_text = ft.Text(
            "0 Baixadas", size=13, weight=ft.FontWeight.BOLD, color=SPOTIFY_GREEN
        )
        self.stat_puladas_text = ft.Text(
            "0 Puladas", size=13, weight=ft.FontWeight.BOLD, color=ft.Colors.BLUE_400
        )
        self.stat_falhas_text = ft.Text(
            "0 Falhas", size=13, weight=ft.FontWeight.BOLD, color=ft.Colors.RED_400
        )

        self.btn_export_failed = ft.OutlinedButton(
            content="Exportar Falhas (.txt)",
            icon=ft.Icons.DESCRIPTION_OUTLINED,
            visible=False,
            style=ft.ButtonStyle(
                color=t["text_primary"],
                side=ft.BorderSide(1, t["text_muted"]),
                padding=ft.Padding.symmetric(horizontal=14, vertical=12),
                shape=ft.RoundedRectangleBorder(radius=20),
            ),
            on_click=self._on_export_failed_click,
        )

        self.btn_retry_failed = ft.Button(
            content="Tentar Falhas Novamente",
            icon=ft.Icons.REFRESH_ROUNDED,
            visible=False,
            style=ft.ButtonStyle(
                bgcolor=ft.Colors.RED_400,
                color="#FFFFFF",
                padding=ft.Padding.symmetric(horizontal=16, vertical=12),
                shape=ft.RoundedRectangleBorder(radius=20),
            ),
            on_click=self._on_retry_failed_click,
        )

        self.failures_list_column = ft.Column(spacing=4, visible=False)

        self.report_card = ft.Container(
            bgcolor=t["chip_bg"],
            padding=14,
            border_radius=10,
            visible=False,
            content=ft.Column(
                controls=[
                    ft.Row(
                        controls=[
                            ft.Icon(
                                ft.Icons.ANALYTICS_ROUNDED,
                                color=SPOTIFY_GREEN,
                                size=20,
                            ),
                            ft.Text(
                                "Resumo do Processamento:",
                                size=13,
                                weight=ft.FontWeight.BOLD,
                            ),
                            self.stat_baixadas_text,
                            ft.Text("•", color=t["text_muted"]),
                            self.stat_puladas_text,
                            ft.Text("•", color=t["text_muted"]),
                            self.stat_falhas_text,
                            ft.Container(expand=True),
                            self.btn_export_failed,
                            self.btn_retry_failed,
                        ],
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        spacing=10,
                    ),
                    self.failures_list_column,
                ],
                spacing=8,
            ),
        )

        self.log_header_icon = ft.Icon(
            ft.Icons.TERMINAL_ROUNDED, size=16, color=t["text_muted"]
        )
        self.log_header_text = ft.Text(
            "Atividade do Download",
            size=13,
            weight=ft.FontWeight.W_600,
            color=t["text_muted"],
        )

        self.log_box = ft.TextField(
            multiline=True,
            read_only=True,
            min_lines=6,
            max_lines=14,
            filled=True,
            fill_color=t["terminal_bg"],
            border_color=t["terminal_border"],
            border_radius=10,
            text_style=ft.TextStyle(
                font_family="Consolas",
                size=12,
                color=t["terminal_text"],
            ),
            expand=True,
        )

        self.controls_card = ft.Container(
            bgcolor=t["card"],
            padding=18,
            border_radius=14,
            content=ft.Column(
                controls=[
                    ft.Row(
                        controls=[self.url_input, self.btn_add_queue],
                        spacing=6,
                    ),
                    self.queue_column,
                    ft.Row(
                        controls=[
                            self.path_input,
                            self.btn_open_folder,
                            self.format_selector,
                            self.bitrate_selector,
                        ],
                        spacing=10,
                    ),
                    ft.Row(
                        controls=[self.chk_subfolder, self.chk_lrc, self.chk_normalize],
                        spacing=20,
                    ),
                    ft.Row(
                        controls=[
                            self.btn_download,
                            self.btn_cancel,
                            self.btn_clear_queue,
                            self.btn_update_engines,
                            self.progress_ring,
                            ft.Container(expand=True),
                            self.progress_status,
                        ],
                        alignment=ft.MainAxisAlignment.START,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        spacing=12,
                    ),
                    self.progress_bar,
                    self.report_card,
                ],
                spacing=12,
            ),
        )

        self.logs_card = ft.Container(
            bgcolor=t["card"],
            padding=16,
            border_radius=14,
            expand=True,
            content=ft.Column(
                controls=[
                    ft.Row(
                        controls=[self.log_header_icon, self.log_header_text],
                        spacing=6,
                    ),
                    self.log_box,
                ],
                spacing=8,
                expand=True,
            ),
        )

        self.container = ft.Column(
            controls=[self.controls_card, self.logs_card],
            spacing=14,
            expand=True,
            visible=True,
        )
        return self.container

    def apply_theme(self, t: dict):
        self.controls_card.bgcolor = t["card"]
        self.logs_card.bgcolor = t["card"]
        self.report_card.bgcolor = t["chip_bg"]
        self.url_input.fill_color = t["input"]
        self.path_input.fill_color = t["input"]
        self.btn_open_folder.icon_color = t["text_muted"]
        self.format_selector.fill_color = t["input"]
        self.format_selector.bgcolor = t["card"]
        self.bitrate_selector.fill_color = t["input"]
        self.bitrate_selector.bgcolor = t["card"]
        self.progress_bar.bgcolor = t["progress_bg"]
        self.log_header_icon.color = t["text_muted"]
        self.log_header_text.color = t["text_muted"]
        self.log_box.fill_color = t["terminal_bg"]
        self.log_box.border_color = t["terminal_border"]
        self.log_box.text_style = ft.TextStyle(
            font_family="Consolas", size=12, color=t["terminal_text"]
        )
        self._render_queue_ui()

    def _on_settings_changed(self, e=None):
        self.config = save_config(
            {
                "output_path": self.path_input.value,
                "audio_format": self.format_selector.value,
                "bitrate": self.bitrate_selector.value,
                "use_playlist_subfolder": self.chk_subfolder.value,
                "generate_lrc": self.chk_lrc.value,
                "normalize_audio": self.chk_normalize.value,
            }
        )

    async def _on_browse_click(self, e):
        pasta_atual = self.path_input.value
        pasta_segura = resolver_pasta_segura(pasta_atual)
        if pasta_segura != pasta_atual:
            self.path_input.value = pasta_segura
            self._on_settings_changed()
            self.atualizar_log_ui(
                f"[AVISO] A pasta anterior não existe mais. Usando: {pasta_segura}"
            )
            self.page.update()

        pasta_escolhida = await self.folder_picker.get_directory_path(
            dialog_title="Selecione a pasta para salvar as músicas",
            initial_directory=pasta_segura,
        )
        if pasta_escolhida:
            self.path_input.value = pasta_escolhida
            self._on_settings_changed()
            self.page.update()

    def _on_open_folder_click(self, e):
        pasta = resolver_pasta_segura(self.path_input.value)
        if pasta != self.path_input.value:
            self.path_input.value = pasta
            self._on_settings_changed()
            self.page.update()
        if pasta and os.path.isdir(pasta) and os.name == "nt":
            os.startfile(pasta)

    def _on_update_engines_click(self, e):
        if self.download_service.is_running:
            self.atualizar_log_ui("[AVISO] Aguarde o término do download atual.")
            return

        self.btn_update_engines.disabled = True
        self.progress_ring.visible = True
        self.page.update()

        def _worker():
            atualizar_ytdlp_externo(self.atualizar_log_ui)
            if not encontrar_ffmpeg():
                baixar_ffmpeg_externo(self.atualizar_log_ui)
            else:
                self.atualizar_log_ui("[MOTOR] FFmpeg já está instalado e pronto.")

            def _done():
                self.btn_update_engines.disabled = False
                self.progress_ring.visible = False
                self.page.update()

            self.page.run_thread(_done)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_export_failed_click(self, e):
        if not self.last_failures:
            return
        try:
            caminho_txt = exportar_falhas_txt(self.last_failures, self.path_input.value)
            self.atualizar_log_ui(
                f"[RELATÓRIO] Falhas exportadas com sucesso em: {caminho_txt}"
            )
            if os.name == "nt" and os.path.isfile(caminho_txt):
                os.startfile(caminho_txt)
        except Exception as err:
            self.atualizar_log_ui(f"[ERRO] Falha ao exportar .txt: {err}")

    # ================= ALERTA DE MIX DO YOUTUBE =================
    def _contem_mix_youtube(self, url: str) -> bool:
        u = url.lower()
        if ("youtube.com" in u or "youtu.be" in u) and "watch?" in u:
            query = parse_qs(urlparse(url).query)
            lista_id = query.get("list", [""])[0]
            return lista_id.startswith("RD") or "start_radio" in query
        return False

    def _limpar_parametros_mix(self, url: str) -> str:
        parsed = urlparse(url)
        query = parse_qs(parsed.query)
        query.pop("list", None)
        query.pop("start_radio", None)
        query.pop("index", None)
        return urlunparse(parsed._replace(query=urlencode(query, doseq=True)))

    def _perguntar_sobre_mix(self, url: str, iniciar_apos: bool = False):
        def escolher_apenas_uma(e):
            self.page.pop_dialog()
            self._inserir_url_na_fila(self._limpar_parametros_mix(url))
            if iniciar_apos:
                self._disparar_fila()

        def escolher_mix_inteiro(e):
            self.page.pop_dialog()
            self._inserir_url_na_fila(url)
            if iniciar_apos:
                self._disparar_fila()

        dialog = ft.AlertDialog(
            modal=True,
            title=ft.Text("Mix / Rádio do YouTube detectado"),
            content=ft.Text(
                "Este link contém uma playlist automática (Mix) com várias músicas.\n"
                "Como você deseja baixar?"
            ),
            actions=[
                ft.TextButton(
                    content="Baixar Mix Inteiro",
                    on_click=escolher_mix_inteiro,
                ),
                ft.Button(
                    content="Apenas Esta Música",
                    style=ft.ButtonStyle(bgcolor=SPOTIFY_GREEN, color="#000000"),
                    on_click=escolher_apenas_uma,
                ),
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        self.page.show_dialog(dialog)

    # ================= GERENCIAMENTO DE FILA =================
    def _inserir_url_na_fila(self, url: str):
        if not any(q["url"] == url for q in self.queue_items):
            self.queue_items.append({"url": url, "status": "aguardando"})
        self.url_input.value = ""
        self._render_queue_ui()
        self.page.update()

    def _on_add_to_queue(self, e):
        url = self.url_input.value.strip() if self.url_input.value else ""
        if not url:
            return
        if self._contem_mix_youtube(url):
            self._perguntar_sobre_mix(url, iniciar_apos=False)
            return
        self._inserir_url_na_fila(url)

    def _remove_queue_item(self, index: int):
        if 0 <= index < len(self.queue_items) and not self.download_service.is_running:
            self.queue_items.pop(index)
            self._render_queue_ui()
            self.page.update()

    def _on_clear_queue(self, e):
        if not self.download_service.is_running:
            self.queue_items.clear()
            self._render_queue_ui()
            self.page.update()

    def _render_queue_ui(self):
        t = self.themes[self._get_theme()]
        self.queue_column.controls.clear()

        if not self.queue_items:
            self.queue_column.visible = False
            self.btn_clear_queue.visible = False
            return

        self.queue_column.visible = True
        self.btn_clear_queue.visible = not self.download_service.is_running

        status_icons = {
            "aguardando": (ft.Icons.SCHEDULE_ROUNDED, t["text_muted"]),
            "baixando": (ft.Icons.DOWNLOADING_ROUNDED, SPOTIFY_GREEN),
            "concluido": (ft.Icons.CHECK_CIRCLE_ROUNDED, SPOTIFY_GREEN),
            "erro": (ft.Icons.ERROR_ROUNDED, ft.Colors.RED_400),
            "cancelado": (ft.Icons.CANCEL_ROUNDED, ft.Colors.AMBER_400),
        }

        for idx, item in enumerate(self.queue_items):
            ico, cor = status_icons.get(item["status"], (ft.Icons.LINK, t["text_muted"]))
            origem = (
                "YouTube"
                if (
                    "youtube.com" in item["url"].lower()
                    or "youtu.be" in item["url"].lower()
                )
                else "Spotify"
            )

            btn_remove = ft.IconButton(
                icon=ft.Icons.CLOSE_ROUNDED,
                icon_size=16,
                tooltip="Remover da fila",
                visible=not self.download_service.is_running,
                on_click=lambda e, i=idx: self._remove_queue_item(i),
            )

            row_card = ft.Container(
                bgcolor=t["chip_bg"],
                padding=ft.Padding.symmetric(horizontal=12, vertical=6),
                border_radius=8,
                content=ft.Row(
                    controls=[
                        ft.Icon(ico, color=cor, size=18),
                        ft.Text(
                            f"[{origem}]",
                            size=12,
                            weight=ft.FontWeight.BOLD,
                            color=cor,
                        ),
                        ft.Text(
                            item["url"],
                            size=12,
                            color=t["text_primary"],
                            max_lines=1,
                            overflow=ft.TextOverflow.ELLIPSIS,
                            expand=True,
                        ),
                        btn_remove,
                    ],
                    spacing=8,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
            )
            self.queue_column.controls.append(row_card)

    def _update_queue_item_status(self, index: int, estado: str):
        def _update():
            if 0 <= index < len(self.queue_items):
                self.queue_items[index]["status"] = estado
                self._render_queue_ui()
                self.page.update()

        self.page.run_thread(_update)

    # ================= EXECUÇÃO & CALLBACKS =================
    def _on_cancel_click(self, e):
        self.btn_cancel.disabled = True
        self.atualizar_log_ui("[SISTEMA] Solicitando cancelamento...")
        self.download_service.cancel_download()

    def atualizar_progresso_ui(self, atual: int, total: int, status_texto: str):
        def _update():
            self.progress_status.visible = True
            self.progress_bar.visible = True

            if "cancelado" in status_texto.lower() or "erro" in status_texto.lower():
                self.progress_bar.value = (atual / total) if total > 0 else 0
                self.progress_bar.color = ft.Colors.RED_400
                self.progress_status.color = ft.Colors.RED_400
                self.progress_status.value = status_texto
            elif total > 0:
                self.progress_bar.color = SPOTIFY_GREEN
                self.progress_status.color = SPOTIFY_GREEN
                porcentagem = int((atual / total) * 100)
                self.progress_bar.value = atual / total
                self.progress_status.value = (
                    f"{status_texto} ({porcentagem}%)"
                    if f"({porcentagem}%)" not in status_texto
                    else status_texto
                )
            else:
                self.progress_bar.color = SPOTIFY_GREEN
                self.progress_status.color = SPOTIFY_GREEN
                self.progress_bar.value = None
                self.progress_status.value = status_texto

            self.page.update()

        if threading.current_thread() is threading.main_thread():
            _update()
        else:
            self.page.run_thread(_update)

    def atualizar_log_ui(self, mensagem: str):
        def _update():
            linhas_atuais = self.log_box.value.split("\n") if self.log_box.value else []
            linhas_atuais.append(mensagem)
            if len(linhas_atuais) > 250:
                linhas_atuais = linhas_atuais[-250:]
            self.log_box.value = "\n".join(linhas_atuais)
            self.page.update()

        if threading.current_thread() is threading.main_thread():
            _update()
        else:
            self.page.run_thread(_update)

    def _finalizar_ui(self, sucesso: bool, relatorio: dict):
        def _reset():
            self.btn_download.disabled = False
            self.btn_cancel.visible = False
            self.btn_cancel.disabled = False
            self.btn_update_engines.disabled = False
            self.progress_ring.visible = False

            baixadas = relatorio.get("baixadas", 0)
            puladas = relatorio.get("puladas", 0)
            falhas = relatorio.get("falhas", [])
            cancelado = relatorio.get("cancelado", False)

            self.last_failures = list(falhas)

            self.stat_baixadas_text.value = f"{baixadas} Baixada(s)"
            self.stat_puladas_text.value = f"{puladas} Pulada(s)"
            self.stat_falhas_text.value = f"{len(falhas)} Falha(s)"

            self.failures_list_column.controls.clear()
            self.failed_urls_to_retry = []

            if falhas:
                urls_vistas = set()
                for f in falhas:
                    u = f.get("url_origem", "")
                    if u and u not in urls_vistas:
                        urls_vistas.add(u)
                        self.failed_urls_to_retry.append(u)

                for f in falhas[:8]:
                    self.failures_list_column.controls.append(
                        ft.Text(
                            f"• {f['nome']}",
                            size=11,
                            color=ft.Colors.RED_300,
                            max_lines=1,
                            overflow=ft.TextOverflow.ELLIPSIS,
                        )
                    )
                if len(falhas) > 8:
                    self.failures_list_column.controls.append(
                        ft.Text(
                            f"... e mais {len(falhas) - 8} ocorrência(s) no console abaixo.",
                            size=11,
                            color=ft.Colors.RED_300,
                        )
                    )

                self.failures_list_column.visible = True
                self.btn_export_failed.visible = True
                self.btn_retry_failed.visible = len(self.failed_urls_to_retry) > 0
                self.btn_retry_failed.content = (
                    f"Tentar Novamente ({len(self.failed_urls_to_retry)} link)"
                )
            else:
                self.failures_list_column.visible = False
                self.btn_export_failed.visible = False
                self.btn_retry_failed.visible = False

            if not cancelado:
                self.queue_items = [
                    item
                    for item in self.queue_items
                    if item.get("status") not in ("concluido", "aguardando", "baixando")
                ]

            self.report_card.visible = True
            self._render_queue_ui()
            self.page.update()

            if self.on_download_finished_callback:
                self.on_download_finished_callback()

        self.page.run_thread(_reset)

    def _on_retry_failed_click(self, e):
        if not self.failed_urls_to_retry or self.download_service.is_running:
            return
        self.queue_items = [
            {"url": u, "status": "aguardando"} for u in self.failed_urls_to_retry
        ]
        self._render_queue_ui()
        self._disparar_fila()

    def _on_download_click(self, e):
        if self.download_service.is_running:
            return
        url_digitada = self.url_input.value.strip() if self.url_input.value else ""
        if url_digitada:
            if self._contem_mix_youtube(url_digitada):
                self._perguntar_sobre_mix(url_digitada, iniciar_apos=True)
                return
            self._inserir_url_na_fila(url_digitada)
        self._disparar_fila()

    def _disparar_fila(self):
        urls_para_baixar = []
        for item in self.queue_items:
            if item["status"] != "concluido":
                item["status"] = "aguardando"
            urls_para_baixar.append(item["url"])

        if not urls_para_baixar:
            self.atualizar_log_ui("[ERRO] Insira ou adicione uma URL válida.")
            return

        self.log_box.value = ""
        self.report_card.visible = False
        self.btn_download.disabled = True
        self.btn_cancel.visible = True
        self.btn_cancel.disabled = False
        self.btn_clear_queue.visible = False
        self.btn_update_engines.disabled = True
        self.progress_ring.visible = True
        self.progress_status.visible = True
        self.progress_status.color = SPOTIFY_GREEN
        self.progress_status.value = "Iniciando fila..."
        self.progress_bar.visible = True
        self.progress_bar.color = SPOTIFY_GREEN
        self.progress_bar.value = None
        self._render_queue_ui()
        self.page.update()

        self.download_service.start_queue(
            urls=urls_para_baixar,
            output_path=self.path_input.value,
            audio_format=self.format_selector.value,
            bitrate=self.bitrate_selector.value,
            use_playlist_subfolder=self.chk_subfolder.value,
            generate_lrc=self.chk_lrc.value,
            normalize_audio=self.chk_normalize.value,
            log_callback=self.atualizar_log_ui,
            progress_callback=self.atualizar_progresso_ui,
            queue_item_callback=self._update_queue_item_status,
            on_complete=self._finalizar_ui,
        )