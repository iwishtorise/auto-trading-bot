"""
Auto Trading Bot — Flask execution server with two explicit modes, selected by BROKER:
    mock  -> simulador interno (mock_mt5.py); modo por defeito em todas as plataformas.
    mt5   -> MetaTrader 5 em Windows; exige opt-in explícito e DRY_RUN=false explícito.
             Defina CONFIRM_REAL_BROKER=I_UNDERSTAND_REAL_TRADING e instale
             requirements-windows.txt. Não existe fallback para mock.

Configuração por variáveis de ambiente (nunca colocar credenciais no código):
    MT5_ACCOUNT          login ESPERADO do terminal (pin; nao autentica)
    MT5_PASSWORD         nao usada: o servidor anexa ao terminal ja autenticado
    MT5_SERVER           servidor esperado da corretora (pin)
    MT5_PATH             (opcional) caminho do terminal64.exe
    API_TOKEN            token secreto (obrigatório; mínimo 24 caracteres)
    ALLOWED_SYMBOLS      símbolos permitidos, separados por vírgula (ex: US100,EURUSD)
    ALLOWED_ORIGINS      origens CORS permitidas, separadas por vírgula (ex: https://meu-dashboard.com)
    MAX_DAILY_LOSS_PCT   kill-switch, % da conta (default 2.0)
    RISK_PER_TRADE_PCT   risco por operação, % do saldo (default 0.5)
    MIN_RR               rácio mínimo TP/SL (default 1.5, ver risk_defaults.py)
    MAX_LOTS             limite absoluto de lotes por ordem (default 1.0)
    MAX_OPEN_POSITIONS   posições abertas simultâneas deste sistema (default 1)
    AUTO_FLATTEN         "true" fecha tudo quando o kill-switch dispara (default false)
    DRY_RUN              "true" só valida a ordem, não a envia (default true)
    HOST / PORT          default 127.0.0.1 / 5000
    BROKER               mock | mt5 (default mock)
    CONFIRM_REAL_BROKER  para mt5, valor exato I_UNDERSTAND_REAL_TRADING
    KILL_LOCK_FILE       caminho do ficheiro de bloqueio do kill-switch

Exemplo de pedido:
    POST /execute_trade
    Header: X-API-Token: <o teu token>
    {"symbol": "US100", "action": "BUY", "stop_loss": 40, "take_profit": 150, "signal_id": "sig_123"}
    (stop_loss e take_profit em PONTOS de preço, ambos obrigatórios)
"""

import atexit
import hmac
import json
import logging
import math
import os
import subprocess
import sys
import threading
import hashlib
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from functools import wraps
from pathlib import Path
from dotenv import load_dotenv

from flask import Flask, jsonify, request
from flask_cors import CORS
from trade_state import TradeState
from risk_defaults import (
    DEFAULT_MIN_RR,
    DEFAULT_RISK_PER_TRADE_PCT,
    DEFAULT_MAX_DAILY_LOSS_PCT,
    DEFAULT_MAX_LOTS,
    DEFAULT_MAX_OPEN_POSITIONS,
)
from rejection_log import registar_rejeicao, registar_avaliacao
from calendar_us import motivo_fechado
from symbol_alias import normalizar

load_dotenv(override=True)

# --------------------------------------------------------------------------- #
# Configuração
# --------------------------------------------------------------------------- #

def _env_bool(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).strip().lower() in ("1", "true", "yes", "sim")


def _env_float(name: str, default: float) -> float:
    try:
        value = float(os.getenv(name, default))
    except ValueError:
        sys.exit(f"Variável de ambiente {name} inválida.")
    if not math.isfinite(value):
        sys.exit(f"Variável de ambiente {name} tem de ser finita.")
    return value

# Estado global de idempotência
TS = TradeState()

MT5_ACCOUNT = int(os.getenv("MT5_ACCOUNT", "0"))
MT5_PASSWORD = os.getenv("MT5_PASSWORD", "")
MT5_SERVER = os.getenv("MT5_SERVER", "")
MT5_PATH = os.getenv("MT5_PATH", "")

API_TOKEN = os.getenv("API_TOKEN", "")
ALLOWED_SYMBOLS = {s.strip() for s in os.getenv("ALLOWED_SYMBOLS", "").split(",") if s.strip()}
ALLOWED_ORIGINS = [o.strip() for o in os.getenv("ALLOWED_ORIGINS", "").split(",") if o.strip()]

MAX_DAILY_LOSS_PCT = _env_float("MAX_DAILY_LOSS_PCT", DEFAULT_MAX_DAILY_LOSS_PCT)
RISK_PER_TRADE_PCT = _env_float("RISK_PER_TRADE_PCT", DEFAULT_RISK_PER_TRADE_PCT)
MIN_RR = _env_float("MIN_RR", DEFAULT_MIN_RR)
# De onde veio o MIN_RR efectivo: "env" se o .env o definiu, "default" caso contrario.
# Fica no ledger de rejeicoes para que o registo nao minta sobre o valor usado.
MIN_RR_FONTE = "env" if os.getenv("MIN_RR") not in (None, "") else "default"

MAX_LOTS = _env_float("MAX_LOTS", DEFAULT_MAX_LOTS)
MAX_OPEN_POSITIONS = int(_env_float("MAX_OPEN_POSITIONS", DEFAULT_MAX_OPEN_POSITIONS))
AUTO_FLATTEN = _env_bool("AUTO_FLATTEN", False)
DRY_RUN = _env_bool("DRY_RUN", True)

HOST = os.getenv("HOST", "127.0.0.1")
PORT = int(os.getenv("PORT", "5000"))

BROKER = os.getenv("BROKER", "mock").strip().lower()
if BROKER not in ("mt5", "mock"):
    sys.exit("BROKER deve ser mt5 ou mock.")


def _load_broker():
    """Load only the explicitly selected broker; never fall back silently."""
    # Phase 2 safety: PHASE2_FORCE_SIMULATION=1 forces mock regardless of BROKER setting
    if os.getenv("PHASE2_FORCE_SIMULATION", "1") == "1":
        import mock_mt5
        return mock_mt5, "mock"

    if BROKER == "mock":
        import mock_mt5
        return mock_mt5, "mock"

    if os.getenv("CONFIRM_REAL_BROKER") != "I_UNDERSTAND_REAL_TRADING":
        sys.exit(
            "BROKER=mt5 exige CONFIRM_REAL_BROKER=I_UNDERSTAND_REAL_TRADING. "
            "MT5 não foi importado nem inicializado."
        )
    if os.getenv("DRY_RUN") != "false":
        sys.exit(
            "BROKER=mt5 exige DRY_RUN=false definido explicitamente. "
            "MT5 não foi importado nem inicializado."
        )
    try:
        import MetaTrader5
    except ImportError:
        sys.exit("BROKER=mt5 selecionado, mas MetaTrader5 não está instalado. Não foi usado fallback para mock.")
    return MetaTrader5, "mt5"

def _validate_config():
    """Validate the minimum API authentication and allowed-symbol configuration."""
    problems = []
    if len(API_TOKEN) < 24:
        problems.append("API_TOKEN must be at least 24 characters")
    if not ALLOWED_SYMBOLS:
        problems.append("ALLOWED_SYMBOLS cannot be empty")
    positive_limits = {
        "RISK_PER_TRADE_PCT": RISK_PER_TRADE_PCT,
        "MIN_RR": MIN_RR,
        "MAX_LOTS": MAX_LOTS,
        "MAX_DAILY_LOSS_PCT": MAX_DAILY_LOSS_PCT,
        "MAX_OPEN_POSITIONS": MAX_OPEN_POSITIONS,
    }
    for name, value in positive_limits.items():
        if not math.isfinite(value) or value <= 0:
            problems.append(f"{name} must be finite and greater than zero")
    if problems:
        sys.exit("Configuração inválida:\n - " + "\n - ".join(problems))

mt5, BROKER_KIND = _load_broker()
MAGIC = 100200
LOCK_FILE = Path(os.getenv("KILL_LOCK_FILE") or Path(__file__).with_name("kill_switch.lock.json"))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    handlers=[logging.FileHandler("execution_server.log", encoding="utf-8"), logging.StreamHandler()],
)
log = logging.getLogger("exec")

app = Flask(__name__)
CORS(
    app,
    origins=ALLOWED_ORIGINS or [],
    allow_headers=["Content-Type", "X-API-Token"],
    methods=["GET", "POST"],
)

mt5_lock = threading.Lock()

def require_token(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        supplied = request.headers.get("X-API-Token", "")
        if not API_TOKEN or not hmac.compare_digest(supplied.encode(), API_TOKEN.encode()):
            log.warning("Acesso não autorizado de %s para %s", request.remote_addr, request.path)
            return jsonify({"status": "error", "message": "Não autorizado."}), 401
        return fn(*args, **kwargs)
    return wrapper

def connect_broker() -> bool:
    # Anexa ao terminal JA autenticado: initialize sem credenciais nao troca de
    # conta. Mesma convencao do watchdog_the terminal e do executor the terminal. A password do
    # .env pode pertencer a outra conta; neste caminho nao e usada.
    kwargs = {"timeout": 15000}
    if MT5_PATH:
        kwargs["path"] = MT5_PATH
    if not mt5.initialize(**kwargs):
        log.error("Erro ao anexar ao terminal MT5: %s", mt5.last_error())
        return False
    acc = mt5.account_info()
    if acc is None:
        log.error("account_info() devolveu None — recusado arrancar (fail-closed).")
        return False
    if BROKER_KIND == "mt5":
        if MT5_ACCOUNT and acc.login != MT5_ACCOUNT:
            log.critical("CONTA DIFERENTE DA ESPERADA (ligada=%s, esperada=%s). "
                         "Recusado arrancar; nao troco de conta.", acc.login, MT5_ACCOUNT)
            return False
        if MT5_SERVER and acc.server != MT5_SERVER:
            log.critical("SERVIDOR DIFERENTE DO ESPERADO (ligado=%s, esperado=%s). "
                         "Recusado arrancar.", acc.server, MT5_SERVER)
            return False
    _modo = getattr(acc, "trade_mode", None)
    if _modo != mt5.ACCOUNT_TRADE_MODE_DEMO and os.getenv("ALLOW_REAL_ACCOUNT") != "I_UNDERSTAND_REAL":
        log.critical("CONTA NAO E DEMO (trade_mode=%s, login=%s). Recusado por seguranca. "
                     "Se for mesmo real, ALLOW_REAL_ACCOUNT=I_UNDERSTAND_REAL.", _modo, acc.login)
        return False
    log.info("Ligado (%s). Conta %s (%s) | modo: %s",
             "SIMULADOR" if BROKER_KIND == "mock" else "MT5",
             acc.login, "DEMO" if acc.trade_mode == mt5.ACCOUNT_TRADE_MODE_DEMO else "REAL / OUTRO",
             "DRY_RUN" if DRY_RUN else "EXECUÇÃO" + (" SIMULADA" if BROKER_KIND == "mock" else " REAL"))
    return True
def ensure_connected() -> bool:
    if mt5.terminal_info() is None:
        log.warning("Terminal desligado, a tentar religar...")
        return connect_broker()
    return True

def _today_key() -> str:
    # BUG-FIX-10: use UTC so kill-switch date matches daily_pnl_stats() boundary
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")

def _load_lock() -> dict:
    try:
        return json.loads(LOCK_FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError) as e:
        if not isinstance(e, FileNotFoundError):
            log.warning("Erro ao carregar lock: %s", e)
        return {}
    except Exception as e:
        log.warning("Erro inesperado ao carregar lock: %s", e)
        return {}

def _save_lock(info: dict) -> None:
    tmp = LOCK_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(info), encoding="utf-8")
    os.replace(tmp, LOCK_FILE)

# --------------------------------------------------------------------------- #
# A2 - validacao runtime (item 2 do plano mestre)
# --------------------------------------------------------------------------- #
A2_LOG = Path(os.getenv("A2_LOG_FILE", "vs_state/a2_validacao_runtime.jsonl"))
_A2_TICKETS_VISTOS = set()


def _a2_registar(posicoes, acc) -> None:
    """Prova A2: uma posicao viva deste magic TEM de produzir floating_pnl.

    Corre dentro de daily_pnl_stats() (que ja le as posicoes) e escreve uma
    linha por ticket novo. Nunca rebenta o /status: qualquer erro fica no log
    e a resposta segue (A2 e prova, nao e travao de execucao).
    """
    try:
        if not posicoes:
            return
        novos = [p for p in posicoes
                 if getattr(p, "ticket", None) not in _A2_TICKETS_VISTOS]
        if not novos:
            return
        A2_LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(A2_LOG, "a", encoding="utf-8", newline="\n") as f:
            for p in novos:
                linha = {
                    "ts_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "tipo": "A2_VALIDACAO_RUNTIME",
                    "ticket": getattr(p, "ticket", None),
                    "symbol": getattr(p, "symbol", None),
                    "volume": getattr(p, "volume", None),
                    "tipo_pos": getattr(p, "type", None),
                    "price_open": getattr(p, "price_open", None),
                    "price_current": getattr(p, "price_current", None),
                    "sl": getattr(p, "sl", None),
                    "tp": getattr(p, "tp", None),
                    "floating_pnl": round(
                        float(getattr(p, "profit", 0.0))
                        + float(getattr(p, "swap", 0.0)), 2),
                    "login": getattr(acc, "login", None),
                    "equity": getattr(acc, "equity", None),
                    "trade_mode": getattr(acc, "trade_mode", None),
                    "magic": getattr(p, "magic", None),
                }
                f.write(json.dumps(linha, ensure_ascii=False, sort_keys=True) + "\n")
                _A2_TICKETS_VISTOS.add(linha["ticket"])
                log.info("A2_VALIDACAO_RUNTIME ticket=%s floating_pnl=%.2f",
                         linha["ticket"], linha["floating_pnl"])
    except Exception as exc:  # noqa: BLE001 - A2 nunca pode derrubar o /status
        log.warning("A2: nao consegui registar a validacao runtime: %s", exc)


def daily_pnl_stats() -> dict:
    acc = mt5.account_info()
    if acc is None:
        return {
            "start_balance": 0.0,
            "realized": 0.0,
            "floating": 0.0,
            "pnl": 0.0,
            "loss_pct": 0.0,
            "limit_pct": MAX_DAILY_LOSS_PCT,
        }
    # BUG-FIX-09: boundary must be UTC (server deals are timestamped UTC)
    start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    deals = mt5.history_deals_get(start, datetime.now(timezone.utc) + timedelta(days=1)) or []
    realized = sum(
        d.profit + d.commission + d.swap + getattr(d, "fee", 0.0)
        for d in deals
        if d.type in (mt5.DEAL_TYPE_BUY, mt5.DEAL_TYPE_SELL)
        and getattr(d, "magic", 0) == MAGIC
    )
    _pos = mt5.positions_get() or []
    _a2_registar([p for p in _pos if getattr(p, "magic", 0) == MAGIC], acc)
    floating = sum(p.profit + getattr(p, 'swap', 0.0) for p in _pos
                   if getattr(p, 'magic', 0) == MAGIC)
    start_balance = acc.balance - realized
    pnl = realized + floating
    loss_pct = max(0.0, -pnl / start_balance * 100) if start_balance > 0 else 0.0
    return {
        "start_balance": round(start_balance, 2),
        "realized": round(realized, 2),
        "floating": round(floating, 2),
        "pnl": round(pnl, 2),
        "loss_pct": round(loss_pct, 3),
        "limit_pct": MAX_DAILY_LOSS_PCT,
    }

def flatten_all() -> list:
    results = []
    for pos in mt5.positions_get() or []:
        if pos.magic != MAGIC:
            continue
        tick = mt5.symbol_info_tick(pos.symbol)
        if not tick:
            continue
        is_buy = pos.type == mt5.POSITION_TYPE_BUY
        req = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": pos.symbol,
            "volume": pos.volume,
            "type": mt5.ORDER_TYPE_SELL if is_buy else mt5.ORDER_TYPE_BUY,
            "position": pos.ticket,
            "price": tick.bid if is_buy else tick.ask,
            "deviation": 30,
            "magic": MAGIC,
            "comment": "Kill-switch flatten",
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": pick_filling(pos.symbol),
        }
        res = mt5.order_send(req)
        results.append({"ticket": pos.ticket, "retcode": getattr(res, "retcode", None)})
    return results

def kill_switch_active() -> tuple:
    lock = _load_lock()
    stats = daily_pnl_stats()
    if lock.get("date") == _today_key():
        return True, stats
    if stats["loss_pct"] >= MAX_DAILY_LOSS_PCT:
        log.critical("KILL-SWITCH ACIONADO: perda diária %.2f%% >= %.2f%%",
                     stats["loss_pct"], MAX_DAILY_LOSS_PCT)
        _save_lock({"date": _today_key(), "triggered_at": datetime.now().isoformat(), "stats": stats})
        if AUTO_FLATTEN and not DRY_RUN:
            log.critical("A fechar posições: %s", flatten_all())
        return True, stats
    return False, stats

def get_stable_comment(signal_id: str) -> str:
    """Gera um comentário determinístico SHA-256 (máx 31 caracteres)."""
    hash_val = hashlib.sha256(signal_id.encode()).hexdigest()
    return f"S:{hash_val[:20]}"

def pick_filling(symbol: str):
    """Implementação rigorosa MQL5 filling mode."""
    info = mt5.symbol_info(symbol)
    if info is None:
        return None

    # No MT5 real, filling_mode é um bitmask:
    # SYMBOL_FILLING_FOK = 1, SYMBOL_FILLING_IOC = 2, SYMBOL_FILLING_RETURN = 4
    mode = getattr(info, "filling_mode", 0)

    if mode & 1:
        return mt5.ORDER_FILLING_FOK
    if mode & 2:
        return mt5.ORDER_FILLING_IOC
    if mode & 4:
        return mt5.ORDER_FILLING_RETURN

    log.error("Nenhum modo de preenchimento suportado para %s", symbol)
    return None

def verify_signal_execution(signal_id: str):
    """
    Verifies rigorously if a signal_id was executed.
    Returns: True (Executed), False (Definitely NOT executed), None (Uncertain).
    """
    comment = get_stable_comment(signal_id)
    try:
        # 1. Check open positions
        positions = mt5.positions_get() or [] or []
        if positions:
            for p in positions:
                if getattr(p, "comment", "") == comment:
                    return True

        # 2. Check history
        # BUG-FIX-11: use UTC; extend upper bound to +4h to cover MT5 server
        # offset (+7200s / UTC+2) plus margin. Original +1h missed recent deals.
        start = datetime.now(timezone.utc) - timedelta(days=1)
        deals = mt5.history_deals_get(start, datetime.now(timezone.utc) + timedelta(hours=4))
        if deals:
            for d in deals:
                if getattr(d, "comment", "") == comment:
                    return True

        # 3. Conservative return: Uncertainty = None
        return None
    except Exception:
        return None

def lots_for_risk(info, sl_distance: float, risk_money: float) -> float:
    if info.trade_tick_size <= 0 or info.trade_tick_value <= 0:
        return 0.0
    loss_per_lot = sl_distance / info.trade_tick_size * info.trade_tick_value
    if loss_per_lot <= 0:
        return 0.0
    raw = risk_money / loss_per_lot
    step = info.volume_step or 0.01
    lots = math.floor(raw / step + 1e-9) * step
    decimals = max(0, -int(math.floor(math.log10(step)))) if step < 1 else 0
    return round(min(lots, info.volume_max), decimals)

def error(message: str, code: int = 400, **extra):
    log.warning("Pedido recusado: %s %s", message, extra or "")
    return jsonify({"status": "error", "message": message, **extra}), code

REJ_CSV = Path(os.getenv("REJ_CSV", "rejeicoes_rr.csv"))


def _log_rejeicao_rr(symbol: str, signal_id: str, sl: float, tp: float, rr: float) -> None:
    """Regista cada rejeicao por R:R para se decidir com distribuicao, nao a olho."""
    novo = not REJ_CSV.exists()
    try:
        with open(REJ_CSV, "a", encoding="utf-8", newline="") as f:
            if novo:
                f.write("ts_utc,symbol,signal_id,sl_pts,tp_pts,rr,min_rr\n")
            f.write("%s,%s,%s,%.6g,%.6g,%.4f,%.4f\n" % (
                datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                symbol, signal_id, sl, tp, rr, MIN_RR))
    except OSError as exc:
        log.warning("Nao consegui registar a rejeicao R:R: %s", exc)


@app.route("/status", methods=["GET"])
@require_token
def check_status():
    with mt5_lock:
        if not ensure_connected():
            return jsonify({"status": "offline", "connected": False}), 503
        active, stats = kill_switch_active()
        acc = mt5.account_info()
        return jsonify({
            "status": "online",
            "connected": True,
            "broker": BROKER_KIND,
            "dry_run": DRY_RUN,
            "account_mode": "demo" if acc.trade_mode == mt5.ACCOUNT_TRADE_MODE_DEMO else "real/outro",
            "kill_switch_active": active,
            "daily": stats,
            "allowed_symbols": sorted(ALLOWED_SYMBOLS),
        })

@app.route("/execute_trade", methods=["POST"])
@require_token
def execute_trade():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return error("O corpo do pedido tem de ser um objeto JSON.")

    # ---- validação de entrada ----
    symbol = str(data.get("symbol", "")).strip()
    action = str(data.get("action", "")).upper()
    signal_id = str(data.get("signal_id", "")).strip()
    symbol, _alias = normalizar(symbol)
    if _alias:
        log.warning("SIMBOLO RENOMEADO: '%s' nao existe neste terminal; usado '%s' (%s).", _alias, symbol, signal_id)

    if not signal_id:
        return error("signal_id é obrigatório para execução segura.")

    # B3 (segunda porta): o mercado fechado recusa qualquer ordem, venha de onde vier.
    _agora_et = datetime.now(timezone.utc).astimezone(ZoneInfo("America/New_York"))
    _fechado = motivo_fechado(_agora_et.date())
    if _fechado:
        log.warning("Ordem recusada: mercado fechado (%s) — %s", _fechado, signal_id)
        return error("Mercado fechado: %s. Nenhuma ordem enviada." % _fechado,
                     423, mercado_fechado=_fechado)

    try:
        sl_points = float(data.get("stop_loss", 0))
        tp_points = float(data.get("take_profit", 0))
        requested_lots = float(data["lots"]) if data.get("lots") is not None else None
    except (TypeError, ValueError):
        return error("Valores numéricos inválidos.")

    numeric_inputs = {"stop_loss": sl_points, "take_profit": tp_points}
    if requested_lots is not None:
        numeric_inputs["lots"] = requested_lots
    if any(not math.isfinite(value) for value in numeric_inputs.values()):
        return error("stop_loss, take_profit e lots têm de ser números finitos.")

    if symbol not in ALLOWED_SYMBOLS:
        return error(f"Símbolo '{symbol}' não permitido.", symbol=symbol, allowed=sorted(ALLOWED_SYMBOLS))
    if action not in ("BUY", "SELL"):
        return error("action deve ser 'BUY' ou 'SELL'.")
    if sl_points <= 0 or tp_points <= 0:
        return error("stop_loss e take_profit (em pontos) são obrigatórios e > 0.")
    if requested_lots is not None and requested_lots <= 0:
        return error("lots tem de ser maior que zero.")
    if requested_lots is not None and requested_lots > MAX_LOTS:
        return error(f"lots não pode exceder MAX_LOTS ({MAX_LOTS}).")
    rr = tp_points / sl_points
    if not math.isfinite(rr):
        return error("O rácio R:R tem de ser finito.")
    if rr < MIN_RR:
        _log_rejeicao_rr(symbol, signal_id, sl_points, tp_points, rr)
        # Registo auditavel: sem isto uma rejeicao por R:R e um silencio e nao
        # se distingue "sinal mau" de "travao mal posto".
        registar_rejeicao(
            "RR_ABAIXO_DO_MINIMO",
            rr_medido=round(rr, 4),
            min_rr=MIN_RR,          # valor EFECTIVO em runtime (env > default)
            min_rr_fonte=MIN_RR_FONTE,
            tp_points=tp_points,
            sl_points=sl_points,
            symbol=symbol,
            action=action,
            signal_id=signal_id,
            lots_pedidos=requested_lots,
        )
        return error(f"Rácio R:R {rr:.2f} abaixo do mínimo {MIN_RR}.",
                     rr_medido=round(rr, 4), min_rr=MIN_RR, min_rr_fonte=MIN_RR_FONTE)
    registar_avaliacao(
        "rr_aceite",
        rr_medido=round(rr, 4),
        min_rr=MIN_RR,
        min_rr_fonte=MIN_RR_FONTE,
        symbol=symbol,
        action=action,
        signal_id=signal_id,
        lots_pedidos=requested_lots,
    )
    with mt5_lock:
        if not ensure_connected():
            registar_avaliacao("rr_recusado_a_jusante", motivo="SEM_LIGACAO_MT5",
                               rr_medido=round(rr, 4), symbol=symbol, signal_id=signal_id)
            return error("Sem ligação ao MT5.", 503)

        active, stats = kill_switch_active()
        if active:
            registar_avaliacao("rr_recusado_a_jusante", motivo="KILL_SWITCH_ATIVO",
                               rr_medido=round(rr, 4), symbol=symbol, signal_id=signal_id)
            return error("Kill-switch ativo: negociação bloqueada até amanhã.", 423, daily=stats)

        positions = mt5.positions_get()
        if positions is None:
            return error("Falha ao obter posições (fail-closed).", 503)
        open_positions = [p for p in positions if getattr(p, "magic", 0) == MAGIC]
        if len(open_positions) >= MAX_OPEN_POSITIONS:
            return error(f"Máximo de {MAX_OPEN_POSITIONS} posição(ões) aberta(s) atingido.", 409)

        if not mt5.symbol_select(symbol, True):
            return error(f"Símbolo {symbol} não encontrado na corretora.")
        info = mt5.symbol_info(symbol)
        tick = mt5.symbol_info_tick(symbol)
        if info is None or tick is None:
            return error(f"Sem cotação para {symbol}.", 503)
        if info.trade_mode != mt5.SYMBOL_TRADE_MODE_FULL:
            return error(f"Negociação não está totalmente disponível em {symbol} (mercado fechado?).", 409)

        try:
            symbol_values = {
                "point": float(info.point),
                "trade_stops_level": float(info.trade_stops_level),
                "trade_tick_size": float(info.trade_tick_size),
                "trade_tick_value": float(info.trade_tick_value),
                "volume_min": float(info.volume_min),
                "volume_max": float(info.volume_max),
                "volume_step": float(info.volume_step),
                "bid": float(tick.bid),
                "ask": float(tick.ask),
            }
        except (TypeError, ValueError, OverflowError, AttributeError):
            return error("Cotação ou metadados numéricos do símbolo inválidos.")
        if any(not math.isfinite(value) for value in symbol_values.values()):
            return error("Cotação e metadados numéricos do símbolo têm de ser finitos.")
        if symbol_values["bid"] <= 0 or symbol_values["ask"] <= 0 or symbol_values["ask"] < symbol_values["bid"]:
            return error("A cotação do símbolo tem de ser positiva e válida.")
        if (
            symbol_values["point"] <= 0
            or symbol_values["trade_stops_level"] < 0
            or symbol_values["trade_tick_size"] <= 0
            or symbol_values["trade_tick_value"] <= 0
            or symbol_values["volume_min"] <= 0
            or symbol_values["volume_max"] < symbol_values["volume_min"]
            or symbol_values["volume_step"] <= 0
            or not isinstance(info.digits, int)
            or info.digits < 0
        ):
            return error("Metadados numéricos do símbolo fora dos limites válidos.")

        if requested_lots is not None:
            requested_steps = requested_lots / symbol_values["volume_step"]
            if (
                requested_lots < symbol_values["volume_min"]
                or requested_lots > symbol_values["volume_max"]
                or not math.isfinite(requested_steps)
                or not math.isclose(requested_steps, round(requested_steps), rel_tol=0, abs_tol=1e-8)
            ):
                return error("lots tem de respeitar volume_min, volume_max e volume_step do símbolo.")

        min_dist = symbol_values["trade_stops_level"] * symbol_values["point"]
        if not math.isfinite(min_dist):
            return error("A distância mínima de stops do símbolo é inválida.")
        if (sl_points * symbol_values["point"]) < min_dist or (tp_points * symbol_values["point"]) < min_dist:
            return error(f"SL/TP abaixo da distância mínima da corretora ({min_dist}).")

        acc = mt5.account_info()
        try:
            balance = float(acc.balance)
        except (TypeError, ValueError, OverflowError, AttributeError):
            return error("Saldo da conta inválido.")
        if not math.isfinite(balance) or balance <= 0:
            return error("Saldo da conta tem de ser finito e positivo.")
        risk_money = balance * RISK_PER_TRADE_PCT / 100
        if not math.isfinite(risk_money) or risk_money <= 0:
            return error("Valor de risco calculado tem de ser finito e positivo.")
        try:
            lots = lots_for_risk(info, sl_points * info.point, risk_money)
        except (ValueError, OverflowError, ZeroDivisionError):
            return error("Não foi possível calcular um lote válido para este risco.")
        if requested_lots is not None:
            lots = min(lots, requested_lots)
        lots = min(lots, MAX_LOTS)
        max_allowed_lots = min(MAX_LOTS, symbol_values["volume_max"])
        try:
            final_steps = lots / symbol_values["volume_step"]
        except (TypeError, ValueError, OverflowError, ZeroDivisionError):
            return error("Lote calculado inválido.")
        if (
            not math.isfinite(lots)
            or lots <= 0
            or lots < symbol_values["volume_min"]
            or lots > max_allowed_lots
            or not math.isfinite(final_steps)
            or not math.isclose(final_steps, round(final_steps), rel_tol=0, abs_tol=1e-8)
        ):
            return error(
                "Lote calculado não respeita volume_min, min(MAX_LOTS, volume_max) e volume_step do símbolo.",
                calculated_lots=lots,
                volume_min=info.volume_min,
            )

        is_buy = action == "BUY"
        price = symbol_values["ask"] if is_buy else symbol_values["bid"]
        try:
            sl_price = round(price - sl_points * info.point if is_buy else price + sl_points * info.point, info.digits)
            tp_price = round(price + tp_points * info.point if is_buy else price - tp_points * info.point, info.digits)
        except (ValueError, OverflowError):
            return error("Preço, stop_loss ou take_profit calculado inválido.")
        # Remover validação de positivos para forex (preços podem ser < 1)
        if any(not math.isfinite(value) for value in (price, sl_price, tp_price)):
            return error("Preço, stop_loss e take_profit calculados têm de ser finitos.")

        # ---- Idempotência e Colisões ----
        comment = get_stable_comment(signal_id)
        if TS.check_comment_collision(comment, signal_id):
            return error("Colisão de hash do comentário da ordem. Bloqueio de segurança.", 422)

        # BUG-FIX-13: pass real signal receipt time, not 0.0 placeholder
        import time as _time
        if not TS.mark_pending(signal_id, symbol, "1h", _time.time()):
            return error("Sinal já existe ou foi processado.", 409)

        if DRY_RUN:
            log.info("DRY_RUN: ordem validada mas NÃO enviada: %s", signal_id)
            # Notificar Telegram mesmo em DRY_RUN
            try:
                from telegram_notify import notify_trade
                notify_trade(symbol, action, price, sl_price, tp_price, lots)
            except Exception as _e:
                log.warning("Telegram notify falhou em DRY_RUN: %s", _e)
            return jsonify({"status": "dry_run", "message": "Ordem válida, não enviada (DRY_RUN).", "signal_id": signal_id})

        # ---- Envio da Ordem ----
        order = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": symbol,
            "volume": lots,
            "type": mt5.ORDER_TYPE_BUY if is_buy else mt5.ORDER_TYPE_SELL,
            "price": price,
            "sl": sl_price,
            "tp": tp_price,
            "deviation": 20,
            "magic": MAGIC,
            "comment": comment,
            "type_time": mt5.ORDER_TIME_GTC,
            # type_filling: set by the filling loop below (FOK → IOC → RETURN)
        }

        log.info('ORDER DEBUG: %r', order)
        result = None
        last_check = None

        for filling in (mt5.ORDER_FILLING_FOK, mt5.ORDER_FILLING_IOC, mt5.ORDER_FILLING_RETURN):
            order["type_filling"] = filling
            check = mt5.order_check(order)

            if check is not None and check.retcode == 0:
                result = mt5.order_send(order)
                break

            last_check = check

        if result is None:
            return error("Ordem rejeitada na validação.", 422,
                         retcode=getattr(last_check, "retcode", None),
                         comment=getattr(last_check, "comment", None),
                         mt5_error=mt5.last_error())

        if result.retcode != mt5.TRADE_RETCODE_DONE:
            return error("Falha ao enviar ordem.", 502,
                         retcode=getattr(result, "retcode", None),
                         comment=getattr(result, "comment", None),
                         mt5_error=mt5.last_error())

        TS.mark_processed(signal_id, order_comment=comment)
        log.info("ORDEM EXECUTADA: %s | order=%s price=%s", signal_id, result.order, result.price)

        try:
            from telegram_notify import notify_trade
            notify_trade(symbol, "BUY" if order["type"] == mt5.ORDER_TYPE_BUY else "SELL", result.price, sl_price, tp_price, lots)
        except Exception as _e:
            log.warning("Telegram notify falhou: %s", _e)

        # Return full summary to satisfy tests
        return jsonify({
            "status": "success",
            "order_id": result.order,
            "fill_price": result.price,
            "signal_id": signal_id,
            "price": result.price,
            "sl": sl_price,
            "tp": tp_price,
            "lots": lots
        })

@app.route("/close_all", methods=["POST"])
@require_token
def close_all():
    with mt5_lock:
        if not ensure_connected():
            return error("Sem ligação ao MT5.", 503)
        if DRY_RUN:
            return jsonify({"status": "dry_run", "message": "DRY_RUN ativo, nada foi fechado."})
        results = flatten_all()
        log.warning("close_all executado: %s", results)
        return jsonify({"status": "done", "closed": results})

if BROKER_KIND == "mock":
    @app.route("/mock/move", methods=["POST"])
    @require_token
    def mock_move():
        data = request.get_json(silent=True) or {}
        try:
            points = float(data.get("points", 0))
        except (TypeError, ValueError):
            return error("points inválido.")
        with mt5_lock:
            ensure_connected()
            mid = mt5.move_price(str(data.get("symbol", "US100")), points)
            return jsonify({"status": "ok", "mid": mid})

    @app.route("/mock/reset", methods=["POST"])
    @require_token
    def mock_reset():
        with mt5_lock:
            mt5.reset()
            # TradeState não tem clear_pending_signals, mas o reset do simulador limpa posições.
            # Para limpar a DB, precisaríamos de um método no TS.
            LOCK_FILE.unlink(missing_ok=True)
            return jsonify({"status": "ok", "message": "Simulador e kill-switch repostos."})

# --- A3: instancia unica (guarda entre processos) --------------------------
PID_FILE = Path(os.getenv("PID_FILE", "bot.pid"))


def _pid_vivo(pid: int) -> bool:
    try:
        r = subprocess.run(["tasklist", "/FI", "PID eq %d" % int(pid)],
                           capture_output=True, text=True, timeout=10)
        return str(int(pid)) in (r.stdout or "")
    except Exception:
        return False


def _acquire_single_instance() -> None:
    if PID_FILE.exists():
        try:
            velho = int(PID_FILE.read_text(encoding="utf-8").strip())
        except (ValueError, OSError):
            velho = 0
        if velho and _pid_vivo(velho):
            log.critical("JA EXISTE INSTANCIA (PID %d) — recusado arrancar outra.", velho)
            raise SystemExit("Ja existe uma instancia a correr (PID %d)." % velho)
        log.warning("PID file aponta para PID morto (%s) — a substituir.", velho or "ilegivel")
    PID_FILE.write_text(str(os.getpid()), encoding="utf-8")
    atexit.register(lambda: PID_FILE.unlink(missing_ok=True))


if __name__ == "__main__":
    if BROKER_KIND == "mock":
        if not ALLOWED_SYMBOLS:
            ALLOWED_SYMBOLS.add("US100")
    _validate_config()
    if HOST == "0.0.0.0" and os.getenv("CONFIRM_PUBLIC_BIND") != "I_UNDERSTAND_PUBLIC_EXPOSURE":
        sys.exit(
            "HOST=0.0.0.0 expõe o servidor à rede. Use apenas numa rede privada protegida por VPN/firewall. "
            "Para confirmar e continuar, defina CONFIRM_PUBLIC_BIND=I_UNDERSTAND_PUBLIC_EXPOSURE."
        )
    if BROKER_KIND == "mock":
        log.warning(
            "BROKER=mock — simulador ativo; nenhuma corretora real está ligada. "
            "As operações são simuladas. DRY_RUN=%s.",
            str(DRY_RUN).lower(),
        )
    else:
        log.warning(
            "ATENÇÃO: BROKER=mt5 e DRY_RUN=false. As ordens poderão ser enviadas à conta MT5 configurada. "
            "Confirme que a conta e o ambiente são os pretendidos."
        )
    if not connect_broker():
        sys.exit(1)
    if HOST == "0.0.0.0":
        log.warning("HOST=0.0.0.0 expõe o servidor à rede. VPN/túnel recomendado.")
    _acquire_single_instance()
    # Aviso de arranque: se o MIN_RR efectivo for superior ao maximo R:R
    # medido no historico, nenhum sinal desta estrategia vai passar o filtro
    # -- e isso tem de ser dito UMA vez, em voz alta, antes do primeiro sinal.
    # Nao bloqueia o arranque: o .env e do utilizador e um servico em baixo
    # e pior do que um servico que avisa.
    try:
        from rr_guard_warning import verificar_min_rr_no_arranque

        verificar_min_rr_no_arranque(MIN_RR, MIN_RR_FONTE, log)
    except Exception as _e:  # nunca impedir o arranque por causa de um aviso
        log.warning("Aviso de MIN_RR nao avaliado: %s", _e)
    app.run(host=HOST, port=PORT, threaded=True)






