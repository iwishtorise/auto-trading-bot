"""Ambiente hermetico para os testes do servidor.

Dois problemas que isto resolve, sem alterar a barreira de seguranca:
  1. `execution_server` faz `load_dotenv(override=True)`, pelo que os valores do
     .env real ganham sempre sobre o ambiente do teste. Isso e correcto em producao
     (e o .env que decide o broker) mas torna os testes nao-hermeticos: um teste que
     pede BROKER=mock acaba a importar o mt5 do .env. Aqui neutralizamos o dotenv
     apenas no processo de teste.
  2. Sem .env, a `_validate_config()` exige API_TOKEN>=24 e ALLOWED_SYMBOLS; damos
     um baseline valido, sempre por `setdefault` para que cada teste possa sobrepor.

Nada aqui toca no MetaTrader5 nem em HTTP: o baseline e BROKER=mock + simulacao forcada.
"""
import os

BASELINE = {
    "API_TOKEN": "t" * 32,
    "ALLOWED_SYMBOLS": "USTEC,US100",
    "BROKER": "mock",
    "PHASE2_FORCE_SIMULATION": "1",
    "DRY_RUN": "true",
    "RISK_PER_TRADE_PCT": "0.5",
    "MIN_RR": "1.0",
    "MAX_LOTS": "1.0",
    "MAX_DAILY_LOSS_PCT": "2.0",
    "MAX_OPEN_POSITIONS": "1",
    "MT5_ACCOUNT": "0",
    "MT5_PASSWORD": "",
    "MT5_SERVER": "",
    "MAX_DAILY_TRADES": "50",
}

for _k, _v in BASELINE.items():
    os.environ.setdefault(_k, _v)

import dotenv  # noqa: E402

dotenv.load_dotenv = lambda *a, **k: False
