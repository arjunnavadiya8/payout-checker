"""Run the web service: python manage.py start-db | add-login EMAIL CAFE | serve | stop-db

start-db makes a private PostgreSQL server in .localdb, for this project only.
It does not touch any other PostgreSQL server on the computer.
To use your own server instead, set DATABASE_URL in .env.
"""
import argparse
import getpass
import os
import secrets
import shutil
import subprocess
from datetime import date
from pathlib import Path

ROOT = Path(__file__).parent
LOCAL, PORT = ROOT / ".localdb", 54329     # an unusual port, to stay clear of other servers
QUIET = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def tool(name: str) -> str | None:
    """Find a PostgreSQL program on PATH or in the usual install folders, newest version first."""
    folders = [*Path("C:/Program Files/PostgreSQL").glob("*/bin"), *Path("/usr/lib/postgresql").glob("*/bin")]
    folders = sorted((f for f in folders if f.parent.name.isdigit()), key=lambda f: -int(f.parent.name))
    return next((p for f in folders if (p := shutil.which(name, path=str(f)))), None) or shutil.which(name)


def local_url(home: Path, port: int) -> str:
    return f"postgresql://payout:{(home / 'password').read_text()}@127.0.0.1:{port}/postgres"


def running(home: Path) -> bool:
    return subprocess.run([tool("pg_ctl"), "status", "-D", home / "data"], **QUIET).returncode == 0


def start_db(home: Path, port: int, extra: str = "") -> str:
    """Start the private server, creating it the first time. Returns its address."""
    if not tool("initdb"):
        raise SystemExit("PostgreSQL 15 or newer was not found. Install it, or set DATABASE_URL in .env.")
    if not (home / "data" / "PG_VERSION").exists():
        home.mkdir(parents=True, exist_ok=True)
        (home / "password").write_text(secrets.token_hex(16))
        made = subprocess.run([tool("initdb"), "-D", home / "data", "-U", "payout", "-E", "UTF8", "--locale=C",
                               "-A", "scram-sha-256", f"--pwfile={home / 'password'}"], capture_output=True, text=True)
        if made.returncode:
            raise SystemExit(f"Could not create the database.\n{made.stderr}")
    if not running(home):
        options = f"-p {port} -c listen_addresses=127.0.0.1 -c unix_socket_directories= {extra}"
        # Output goes to a file: the server would keep a pipe open and this script would never end.
        done = subprocess.run([tool("pg_ctl"), "start", "-w", "-D", home / "data", "-l", home / "log.txt", "-o", options], **QUIET)
        if done.returncode:
            raise SystemExit(f"The database did not start. See {home / 'log.txt'}. Is port {port} already in use?")
    return local_url(home, port)


def stop_db(home: Path) -> None:
    subprocess.run([tool("pg_ctl"), "stop", "-w", "-m", "fast", "-D", home / "data"], **QUIET, check=True)


def database_url() -> str:
    from payout_checker.ai import read_env
    url = os.environ.get("DATABASE_URL") or read_env(ROOT / ".env").get("DATABASE_URL")
    if url:
        return url
    if not (LOCAL / "password").exists():
        raise SystemExit("No database yet. Run: python manage.py start-db")
    return local_url(LOCAL, PORT)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = p.add_subparsers(dest="command", required=True)
    commands.add_parser("start-db", help="start the private database")
    commands.add_parser("stop-db", help="stop it; the data is kept")
    login = commands.add_parser("add-login", help="add a login, or change its password")
    login.add_argument("email")
    login.add_argument("cafe", help="the cafe's name; it is created if it is new")
    commands.add_parser("add-key", help="add a cafe with an access key, for programs").add_argument("name")
    serve = commands.add_parser("serve", help="start the web service")
    serve.add_argument("--port", type=int, default=int(os.environ.get("PORT", 8000)))
    serve.add_argument("--demo", action="store_true",
                       help="public demo behind HTTPS: private sample data for each visitor, uploads off, AI limited")
    serve.add_argument("--ai", choices=["gemini", "groq"], default="gemini", help="used only when the owner asks")
    serve.add_argument("--today", type=date.fromisoformat, help="pretend this is today's date, for the sample data")
    args = p.parse_args(argv)

    if args.command == "start-db":
        start_db(LOCAL, PORT)
        print(f"Database running on port {PORT}. Data is in {LOCAL}.")
        return
    if args.command == "stop-db":
        if not (LOCAL / "data").exists() or not running(LOCAL):
            print("The database is not running.")
            return
        stop_db(LOCAL)
        print("Database stopped. Your data is kept.")
        return

    import psycopg
    from payout_checker import accounts, store
    url = database_url()
    try:
        store.migrate(url)
    except psycopg.OperationalError as e:
        raise SystemExit(f"Cannot reach the database. Run: python manage.py start-db\n{e}")
    if args.command == "add-login":
        password = getpass.getpass(f"Password, at least {accounts.MIN_PASSWORD} characters (hidden while you type): ")
        if password != getpass.getpass("Type it again: "):
            raise SystemExit("The two passwords are different. Nothing was changed.")
        try:
            with store.connect(url) as db:
                accounts.set_login(db, store.find_or_add_cafe(db, args.cafe), args.email, password)
        except ValueError as e:
            raise SystemExit(f"{e} Nothing was changed.")
        print(f"{args.email} can now log in to {args.cafe}.")
    elif args.command == "add-key":
        if not args.name.strip():
            raise SystemExit("The cafe needs a name.")
        with store.connect(url) as db:
            key = store.add_cafe(db, args.name)
        print(f"Access key for {args.name}:\n\n  {key}\n\nSave it now. It cannot be shown again.")
    else:
        import uvicorn
        from payout_checker.ai import connect
        from payout_checker.web import WEBSITE, create_app
        if args.demo and "-pooler" in url:
            raise SystemExit("DATABASE_URL uses Neon's pooled address, which does not support the locks this app needs. "
                             "In Neon, turn off 'Connection pooling' and copy the address again.")
        if not (WEBSITE / "index.html").exists():
            raise SystemExit("The website is not built yet. Run: npm --prefix frontend ci && npm --prefix frontend run build")
        if args.demo:   # loaded now, or the first visitor's page would freeze for about 20 seconds on a small host
            import langchain_google_genai, payout_checker.reply_checks  # noqa: E401, F401
        host = "0.0.0.0" if args.demo else "127.0.0.1"      # without --demo, this computer only
        print(f"Open http://127.0.0.1:{args.port}   (Ctrl+C to stop)")

        def connect_agent():
            from payout_checker.investigator import connect as connect_investigator
            return connect_investigator(args.ai, ROOT / ".env")

        app = create_app(url, lambda: connect(args.ai, ROOT / ".env"), {"gemini": "Google Gemini", "groq": "Groq"}[args.ai],
                         lambda: args.today or date.today(), connect_agent, args.demo)
        uvicorn.run(app, host=host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
