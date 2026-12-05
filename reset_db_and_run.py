import os
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent


def use_project_venv() -> None:
    for relative_path in (r"venv\Scripts\python.exe", r".venv\Scripts\python.exe"):
        python = ROOT / relative_path
        if python.is_file() and python.resolve() != Path(sys.executable).resolve():
            raise SystemExit(
                subprocess.call(
                    [str(python), str(Path(__file__).resolve()), *sys.argv[1:]],
                    cwd=ROOT,
                )
            )


def reset_database() -> None:
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.dev")

    import django

    django.setup()

    from django.conf import settings as django_settings
    from django.db import connection

    if not django_settings.DEBUG:
        raise RuntimeError("Refusing to reset the database unless DEBUG=True.")

    database_name = connection.settings_dict.get("NAME")
    if not database_name:
        raise RuntimeError("DATABASE_URL does not specify a database name.")

    print(
        f"Resetting configured {connection.vendor} database: {database_name}",
        flush=True,
    )

    if connection.vendor != "postgresql":
        raise RuntimeError(
            f"Database reset is not supported for '{connection.vendor}'. "
            "This script currently supports PostgreSQL databases."
        )

    if database_name in {"postgres", "template0", "template1"}:
        raise RuntimeError(f"Refusing to delete protected database '{database_name}'.")

    settings = connection.settings_dict
    connection.close()
    settings["NAME"] = "postgres"
    try:
        connection.ensure_connection()
        connection.set_autocommit(True)
        quoted_name = connection.ops.quote_name(database_name)
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT pg_terminate_backend(pid) "
                "FROM pg_stat_activity "
                "WHERE datname = %s AND pid <> pg_backend_pid()",
                [database_name],
            )
            cursor.execute(f"DROP DATABASE IF EXISTS {quoted_name}")
            cursor.execute(f"CREATE DATABASE {quoted_name}")
    finally:
        connection.close()
        settings["NAME"] = database_name


def run_step(command: list[str]) -> None:
    print(f"\n> {' '.join(command)}", flush=True)
    subprocess.run(command, cwd=ROOT, check=True)


def main() -> None:
    use_project_venv()
    os.chdir(ROOT)
    reset_database()

    python = sys.executable
    run_step([python, "manage.py", "makemigrations"])
    run_step([python, "manage.py", "migrate"])
    run_step([python, "seeders/runner.py"])
    run_step([python, "manage.py", "runserver", "0.0.0.0:8000"])


if __name__ == "__main__":
    main()
