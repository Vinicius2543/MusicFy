import os
import webbrowser
import flet as ft
from services.updater_service import baixar_e_aplicar_update, verificar_atualizacao
from views.main_view import MusicFyApp

SPOTIFY_GREEN = "#1DB954"


def _checar_atualizacao_async(page: ft.Page):
    def tarefa():
        info = verificar_atualizacao()
        if not info:
            return

        def aplicar_update(e):
            page.pop_dialog()
            if info.get("type") in ("zip", "exe"):
                ok, msg = baixar_e_aplicar_update(
                    info["download_url"],
                    update_type=info["type"],
                )
                page.show_dialog(
                    ft.SnackBar(
                        content=ft.Text(msg),
                        bgcolor=SPOTIFY_GREEN if ok else ft.Colors.RED_400,
                    )
                )
                if ok:
                    page.window.destroy()
            else:
                webbrowser.open(info["download_url"])

        dlg = ft.AlertDialog(
            modal=True,
            title=ft.Text(f"Nova versão disponível: {info['version']}"),
            content=ft.Column(
                controls=[
                    ft.Text(
                        "Novidades desta atualização:",
                        weight=ft.FontWeight.BOLD,
                        size=12,
                    ),
                    ft.Text(info["notes"], size=12),
                ],
                tight=True,
                width=380,
                spacing=8,
            ),
            actions=[
                ft.TextButton(
                    content="Depois",
                    on_click=lambda _: page.pop_dialog(),
                ),
                ft.Button(
                    content="Atualizar Agora",
                    style=ft.ButtonStyle(bgcolor=SPOTIFY_GREEN, color="#000000"),
                    on_click=aplicar_update,
                ),
            ],
        )
        page.show_dialog(dlg)

    page.run_thread(tarefa)


def main(page: ft.Page):
    base_dir = os.path.dirname(os.path.abspath(__file__))
    icon_path = os.path.join(base_dir, "assets", "icon.ico")
    if os.path.exists(icon_path):
        page.window.icon = icon_path

    app = MusicFyApp(page)
    app.build()

    _checar_atualizacao_async(page)


if __name__ == "__main__":
    base_dir = os.path.dirname(os.path.abspath(__file__))
    assets_path = os.path.join(base_dir, "assets")
    ft.run(main, assets_dir=assets_path)