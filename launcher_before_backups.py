import os
import sys
import threading
from pathlib import Path

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

from django.conf import settings
from django.core.wsgi import get_wsgi_application
from django.contrib.staticfiles.handlers import StaticFilesHandler
from waitress import serve
import webview


def prepare_application():
    if getattr(sys, "frozen", False):
        local_app_data = Path(
            os.environ.get(
                "LOCALAPPDATA",
                str(Path.home() / "AppData" / "Local"),
            )
        )
        data_folder = local_app_data / "ShopGuard"
        data_folder.mkdir(parents=True, exist_ok=True)

        settings.DATABASES["default"]["NAME"] = str(
            data_folder / "shopguard.sqlite3"
        )
        settings.MEDIA_ROOT = str(data_folder / "media")

    application = get_wsgi_application()

    if getattr(sys, "frozen", False):
        from django.core.management import call_command

        call_command("migrate", interactive=False)

    return StaticFilesHandler(application)


def main():
    application = prepare_application()

    server_thread = threading.Thread(
        target=serve,
        args=(application,),
        kwargs={"host": "127.0.0.1", "port": 8765},
        daemon=True,
    )
    server_thread.start()

    webview.create_window(
        "ShopGuard",
        "http://127.0.0.1:8765/",
        width=1280,
        height=800,
    )

    webview.start()


if __name__ == "__main__":
    main()
