import os
import sys
import sqlite3
import tempfile
import threading
from contextlib import closing
from datetime import date
from pathlib import Path

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

from django.conf import settings
from django.core.wsgi import get_wsgi_application
from django.contrib.staticfiles.handlers import StaticFilesHandler
from waitress import serve
import webview


def backup_database(data_folder, replace=False):
    database = data_folder / "shopguard.sqlite3"
    temporary_file = None

    try:
        if not database.exists() or database.stat().st_size == 0:
            return

        backup_folder = data_folder / "Backups"
        backup_folder.mkdir(parents=True, exist_ok=True)

        backup_file = backup_folder / f"shopguard_{date.today().isoformat()}.sqlite3"

        if backup_file.exists() and not replace:
            return

        descriptor, temporary_name = tempfile.mkstemp(
            suffix=".tmp", dir=backup_folder
        )
        os.close(descriptor)
        temporary_file = Path(temporary_name)

        with closing(sqlite3.connect(str(database))) as source:
            with closing(sqlite3.connect(str(temporary_file))) as destination:
                source.backup(destination)

        temporary_file.replace(backup_file)
        print(f"Backup saved to {backup_file}")

    except (OSError, sqlite3.Error) as error:
        print(f"Backup could not be saved: {error}")

    finally:
        if temporary_file is not None:
            temporary_file.unlink(missing_ok=True)


def prepare_application():
    data_folder = None

    if getattr(sys, "frozen", False):
        data_folder = Path(sys.executable).parent / "ShopGuardData"
        data_folder.mkdir(parents=True, exist_ok=True)

        settings.DATABASES["default"]["NAME"] = str(
            data_folder / "shopguard.sqlite3"
        )
        settings.MEDIA_ROOT = str(data_folder / "media")

        backup_database(data_folder)

    application = get_wsgi_application()

    if data_folder is not None:
        from django.core.management import call_command
        call_command("migrate", interactive=False)

    return StaticFilesHandler(application), data_folder


def main():
    application, data_folder = prepare_application()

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

    if data_folder is not None:
        backup_database(data_folder, replace=True)


if __name__ == "__main__":
    main()
