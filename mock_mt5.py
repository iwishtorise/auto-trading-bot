"""
Simulador mÃ­nimo da biblioteca MetaTrader5, usado pelo execution_server.py
quando a biblioteca real nÃ£o existe (Mac/Linux) ou com BROKER=mock.

Simulates a Nasdaq 100 index (US100): 1 point = 1 USD per lot, 1-point spread,
conta demo de 50 000 USD. O preÃ§o nÃ£o se mexe sozinho: usa move_price() (ou o
endpoint /mock/move do servidor) para o deslocar e ver stops, perdas e o
kill-switch a funcionar.

NÃƒO valida o que sÃ³ a corretora real valida: sÃ­mbolo, valor do ponto,
preenchimento, horÃ¡rios, slippage.
"""

import time
import random
from datetime import datetime, timezone
from types import SimpleNamespace as NS

# Constantes (valores iguais aos da biblioteca real)
ACCOUNT_TRADE_MODE_DEMO = 0
ORDER_TYPE_BUY = 0
ORDER_TYPE_SELL = 1
POSITION_TYPE_BUY = 0
POSITION_TYPE_SELL = 1
DEAL_TYPE_BUY = 0
DEAL_TYPE_SELL = 1
DEAL_TYPE_BALANCE = 2
TRADE_ACTION_DEAL = 1
ORDER_TIME_GTC = 0
ORDER_FILLING_FOK = 0
ORDER_FILLING_IOC = 1
ORDER_FILLING_RETURN = 2
SYMBOL_TRADE_MODE_FULL = 4
TRADE_RETCODE_DONE = 10009

RETCODE_INVALID_REQUEST = 10013
RETCODE_INVALID_VOLUME = 10014
RETCODE_INVALID_STOPS = 10016

INITIAL_BALANCE = 50000.0
INITIAL_MID = 21000.0
SPREAD = 1.0

_SYMBOLS = {
    # 1 ponto de indice = 1 USD por lote (e o que o docstring deste modulo promete).
    # Com point=0.1/tick_value=0.1 a aritmetica do servidor saia furada: min_dist de
    # 50*0.1=5,0 chumbava SL de 40 pontos e o dimensionamento dava 62,5 lotes em vez
    # de 6,25. stops_level=10 mantem o caso "SL de 5 pontos rejeitado" dos testes.
    "USTEC": dict(digits=0, point=1.0, tick_size=1.0, tick_value=1.0,
                  volume_min=0.01, volume_max=100.0, volume_step=0.01, stops_level=10),
    # Canonical name used by many MT5 terminals (see symbol_alias.py).
    "US100": dict(digits=0, point=1.0, tick_size=1.0, tick_value=1.0,
                  volume_min=0.01, volume_max=100.0, volume_step=0.01, stops_level=10),
    "EURUSD": dict(digits=5, point=0.00001, tick_size=0.00001, tick_value=0.00001,
                   volume_min=0.01, volume_max=100.0, volume_step=0.01, stops_level=50),
    "GBPUSD": dict(digits=5, point=0.00001, tick_size=0.00001, tick_value=0.00001,
                   volume_min=0.01, volume_max=100.0, volume_step=0.01, stops_level=50),
    "USDJPY": dict(digits=3, point=0.001, tick_size=0.001, tick_value=0.001,
                   volume_min=0.01, volume_max=100.0, volume_step=0.01, stops_level=50),
    "AUDUSD": dict(digits=5, point=0.00001, tick_size=0.00001, tick_value=0.00001,
                   volume_min=0.01, volume_max=100.0, volume_step=0.01, stops_level=50),
    "USDCAD": dict(digits=5, point=0.00001, tick_size=0.00001, tick_value=0.00001,
                   volume_min=0.01, volume_max=100.0, volume_step=0.01, stops_level=50),
}

_state = {}
# Simulation settings
sim_latency = 0.0
sim_fail_rate = 0.0

def set_simulation_params(latency=0.0, fail_rate=0.0):
    global sim_latency, sim_fail_rate
    sim_latency = latency
    sim_fail_rate = fail_rate

def reset(balance: float = INITIAL_BALANCE) -> None:
    global sim_latency, sim_fail_rate
    sim_latency = 0.0
    sim_fail_rate = 0.0
    _state.clear()
    _state["fail_positions"] = False
    _state["fail_deals"] = False
    _state.update(
        connected=False,
        balance=balance,
        positions={},
        deals=[],
        next_ticket=1000,
        mid={
            "USTEC": INITIAL_MID,
            "US100": INITIAL_MID,
            "EURUSD": 1.1000,
            "GBPUSD": 1.3000,
            "USDJPY": 150.000,
            "AUDUSD": 0.6500,
            "USDCAD": 1.3500,
        },
    )

reset()

# --------------------------------------------------------------------------- #
# LigaÃ§Ã£o
# --------------------------------------------------------------------------- #

def initialize(*args, **kwargs) -> bool:
    _state["connected"] = True
    return True

def shutdown() -> None:
    _state["connected"] = False

def last_error():
    return (1, "Success")

def terminal_info():
    return NS(connected=True) if _state["connected"] else None

# --------------------------------------------------------------------------- #
# SÃ­mbolos e preÃ§os
# --------------------------------------------------------------------------- #

def symbol_select(symbol, enable=True) -> bool:
    return symbol in _SYMBOLS

def symbol_info(symbol):
    spec = _SYMBOLS.get(symbol)
    if spec is None:
        return None
    return NS(
        digits=spec["digits"], point=spec["point"],
        trade_tick_size=spec["tick_size"], trade_tick_value=spec["tick_value"],
        volume_min=spec["volume_min"], volume_max=spec["volume_max"], volume_step=spec["volume_step"],
        trade_stops_level=spec["stops_level"],
        trade_mode=SYMBOL_TRADE_MODE_FULL,
        filling_mode=3,  # FOK | IOC
    )

def symbol_info_tick(symbol):
    spec = _SYMBOLS.get(symbol)
    mid = _state["mid"].get(symbol)
    if spec is None or mid is None:
        return None
    d = spec["digits"]
    return NS(bid=round(mid - SPREAD / 2, d), ask=round(mid + SPREAD / 2, d), time=datetime.now())

def _value_per_point(symbol) -> float:
    spec = _SYMBOLS[symbol]
    return spec["tick_value"] / spec["tick_size"]

def _floating(pos) -> float:
    tick = symbol_info_tick(pos.symbol)
    if pos.type == POSITION_TYPE_BUY:
        move = tick.bid - pos.price_open
    else:
        move = pos.price_open - tick.ask
    return move * pos.volume * _value_per_point(pos.symbol)

# --------------------------------------------------------------------------- #
# Conta, posiÃ§Ãµes, histÃ³rico
# --------------------------------------------------------------------------- #

def account_info():
    floating = sum(_floating(p) for p in _state["positions"].values())
    return NS(login=99999999, trade_mode=ACCOUNT_TRADE_MODE_DEMO,
              balance=_state["balance"], profit=floating, equity=_state["balance"] + floating)

def positions_get(**kwargs):
    """Fiel ao MT5 real: devolve tupla, VAZIA quando nao ha posicoes.

    O MT5 so devolve None em erro de comunicacao. A versao anterior devolvia None
    com zero posicoes, o que fazia o servidor responder 503 a tudo (fail-closed)
    e tornava qualquer teste contra o mock impossÃ­vel. Para continuar a testar o
    fail-closed usa-se simulate_positions_failure(True).
    """
    if _state.get("fail_positions"):
        return None
    def _snap(p):
        d = vars(p).copy()
        # MT5 positions expose live profit/swap; the server reads p.profit.
        try:
            d["profit"] = _floating(p)
        except Exception:
            d["profit"] = 0.0
        d.setdefault("swap", 0.0)
        return NS(**d)
    pos = tuple(_snap(p) for p in _state["positions"].values())
    sym = kwargs.get("symbol")
    if sym:
        pos = tuple(p for p in pos if p.symbol == sym)
    return pos

def history_deals_get(start, end):
    if _state.get("fail_deals"):
        return None
    def _aware(x):
        return x if getattr(x, "tzinfo", None) is not None else x.replace(tzinfo=timezone.utc)
    return tuple(d for d in _state["deals"] if _aware(start) <= _aware(d.time) <= _aware(end))


def simulate_positions_failure(on: bool = True) -> None:
    _state["fail_positions"] = bool(on)


def simulate_deals_failure(on: bool = True) -> None:
    _state["fail_deals"] = bool(on)

# --------------------------------------------------------------------------- #
# Ordens
# --------------------------------------------------------------------------- #

def _validate(req):
    if "position" in req:
        if req["position"] not in _state["positions"]:
            return (RETCODE_INVALID_REQUEST, "PosiÃ§Ã£o inexistente")
        return None
    info = symbol_info(req.get("symbol"))
    if info is None:
        return (RETCODE_INVALID_REQUEST, "SÃ­mbolo invÃ¡lido")
    vol = req.get("volume", 0)
    steps = vol / info.volume_step
    if vol < info.volume_min or vol > info.volume_max or abs(steps - round(steps)) > 1e-6:
        return (RETCODE_INVALID_VOLUME, "Volume invÃ¡lido")
    tick = symbol_info_tick(req["symbol"])
    is_buy = req["type"] == ORDER_TYPE_BUY
    ref = tick.ask if is_buy else tick.bid
    min_dist = info.trade_stops_level * info.point
    sl, tp = req.get("sl", 0.0), req.get("tp", 0.0)
    if sl:
        if (is_buy and not sl < ref - min_dist) or (not is_buy and not sl > ref + min_dist):
            return (RETCODE_INVALID_STOPS, "Stop loss invÃ¡lido")
    if tp:
        if (is_buy and not tp > ref + min_dist) or (not is_buy and not tp < ref - min_dist):
            return (RETCODE_INVALID_STOPS, "Take profit invÃ¡lido")
    return None

def order_check(req):
    problem = _validate(req)
    if problem:
        return NS(retcode=problem[0], comment=problem[1])
    return NS(retcode=0, comment="Done")

def _record_deal(pos, deal_type, price, profit, comment=""):
    # O MT5 real marca cada deal com o magic da ordem. Sem isto, o
    # daily_pnl_stats() do servidor (que filtra por magic) nunca soma perdas
    # e o kill-switch nao dispara em simulacao.
    _state["deals"].append(NS(
        time=datetime.now(), type=deal_type, symbol=pos.symbol, volume=pos.volume, price=price,
        profit=profit, commission=0.0, swap=0.0, fee=0.0, position_id=pos.ticket,
        magic=getattr(pos, "magic", 0), order=getattr(pos, "order", pos.ticket),
        comment=comment or pos.comment,
    ))

def _close(pos, price, comment=None) -> float:
    direction = 1 if pos.type == POSITION_TYPE_BUY else -1
    profit = (price - pos.price_open) * direction * pos.volume * _value_per_point(pos.symbol)
    _state["balance"] += profit
    _record_deal(pos, DEAL_TYPE_SELL if pos.type == POSITION_TYPE_BUY else DEAL_TYPE_BUY,
                 price, profit, comment=comment or pos.comment)
    del _state["positions"][pos.ticket]
    return profit

def order_send(req):
    # Simulate latency
    if sim_latency > 0:
        time.sleep(sim_latency)

    # Simulate random failures
    if random.random() < sim_fail_rate:
        return NS(retcode=10001, comment="Simulated Broker Failure", order=0, price=0.0)

    problem = _validate(req)
    if problem:
        return NS(retcode=problem[0], comment=problem[1], order=0, price=0.0)

    if "position" in req:
        pos = _state["positions"][req["position"]]
        tick = symbol_info_tick(pos.symbol)
        price = tick.bid if pos.type == POSITION_TYPE_BUY else tick.ask
        _close(pos, price)
        return NS(retcode=TRADE_RETCODE_DONE, comment="Done", order=pos.ticket, price=price)

    tick = symbol_info_tick(req["symbol"])
    is_buy = req["type"] == ORDER_TYPE_BUY
    price = tick.ask if is_buy else tick.bid
    ticket = _state["next_ticket"]
    _state["next_ticket"] += 1
    pos = NS(ticket=ticket, symbol=req["symbol"], volume=req["volume"],
             type=POSITION_TYPE_BUY if is_buy else POSITION_TYPE_SELL,
             price_open=price, sl=req.get("sl", 0.0), tp=req.get("tp", 0.0),
             magic=req.get("magic", 0), time=datetime.now(), comment=req.get("comment", ""))
    _state["positions"][ticket] = pos
    _record_deal(pos, DEAL_TYPE_BUY if is_buy else DEAL_TYPE_SELL, price, 0.0)
    return NS(retcode=TRADE_RETCODE_DONE, comment="Done", order=ticket, price=price)

def move_price(symbol: str, points: float) -> float:
    _state["mid"][symbol] = round(_state["mid"][symbol] + points, 2)
    tick = symbol_info_tick(symbol)
    for pos in list(_state["positions"].values()):
        if pos.symbol != symbol:
            continue
        if pos.type == POSITION_TYPE_BUY:
            if pos.sl and tick.bid <= pos.sl:
                _close(pos, pos.sl)
            elif pos.tp and tick.bid >= pos.tp:
                _close(pos, pos.tp)
        else:
            if pos.sl and tick.ask >= pos.sl:
                _close(pos, pos.sl)
            elif pos.tp and tick.ask <= pos.tp:
                _close(pos, pos.tp)
    return _state["mid"][symbol]


def copy_rates_range(*args, **kwargs):
    import numpy as np
    # Returns simulated M1 bars (replace with your own data source).
    t_atual = int(datetime.now(timezone.utc).timestamp()) - 3600
    dt = np.dtype([('time', 'i8'), ('open', 'f8'), ('high', 'f8'), ('low', 'f8'), ('close', 'f8'), ('tick_volume', 'i8'), ('spread', 'i8'), ('real_volume', 'i8')])
    res = np.array([(t_atual + i*60, 44500.0, 44520.0, 44480.0, 44500.0, 100, 10, 0) for i in range(30)], dtype=dt)
    return res


TIMEFRAME_M1 = 1

def orders_get(*args, **kwargs):
    return []
