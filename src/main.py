import os
import flet as ft
from views.main_view import MusicFyApp


def main(page: ft.Page):
    base_dir = os.path.dirname(os.path.abspath(__file__))
    icon_path = os.path.join(base_dir, "assets", "icon.ico")
    if os.path.exists(icon_path):
        page.window.icon = icon_path

    app = MusicFyApp(page)
    app.build()


if __name__ == "__main__":
    base_dir = os.path.dirname(os.path.abspath(__file__))
    assets_path = os.path.join(base_dir, "assets")
    ft.run(main, assets_dir=assets_path)