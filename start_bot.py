"""Arranque do bot com verificacao de que a conta e DEMO.

Sem credenciais no codigo: tudo vem do ambiente / .env.
Se MT5_ACCOUNT nao estiver definido, liga ao terminal MT5 ja autenticado.
"""

import os
import subprocess
import sys

from dotenv import load_dotenv

load_dotenv(dotenv_path=".env")


def check_demo_and_start():
    if os.getenv("LIVETRADINGCONFIRMED", "false").lower() == "true":
        print("ABORT: LIVETRADINGCONFIRMED cannot be true.")
        sys.exit(1)

    account_raw = os.getenv("MT5_ACCOUNT", "").strip()
    password = os.getenv("MT5_PASSWORD", "")
    server = os.getenv("MT5_SERVER", "")
    path = os.getenv("MT5_PATH", "")

    kwargs = {}
    if account_raw:
        try:
            account = int(account_raw)
        except ValueError:
            print("ABORT: MT5_ACCOUNT tem de ser numerico.")
            sys.exit(1)
        if not password or not server:
            print("ABORT: MT5_ACCOUNT definido mas falta MT5_PASSWORD/MT5_SERVER no .env.")
            sys.exit(1)
        kwargs.update(login=account, password=password, server=server)
        print(f"A ligar ao MT5 com credenciais do .env (conta {account}).")
    else:
        print("MT5_ACCOUNT ausente: a ligar ao terminal MT5 ja autenticado.")

    if path:
        kwargs["path"] = path

    try:
        import MetaTrader5 as mt5

        if not mt5.initialize(**kwargs):
            print(f"ABORT: MT5 initialization failed: {mt5.last_error()}")
            sys.exit(1)

        acc = mt5.account_info()
        if not acc or acc.trade_mode != mt5.ACCOUNT_TRADE_MODE_DEMO:
            print("ABORT: Account is NOT DEMO. Execution blocked.")
            mt5.shutdown()
            sys.exit(1)

        print(f"DEMO confirmed successfully for account {acc.login} ({acc.balance} {acc.currency}).")
        mt5.shutdown()
    except Exception as e:
        print(f"ABORT: MT5 connection/DEMO verification failed with exception: {e}")
        sys.exit(1)

    print("Starting execution_server.py...")
    proc = subprocess.Popen([sys.executable, "execution_server.py"])

    with open("bot.pid", "w") as pid_file:
        pid_file.write(str(proc.pid))

    print(f"Bot started successfully with PID {proc.pid}")


if __name__ == "__main__":
    check_demo_and_start()
