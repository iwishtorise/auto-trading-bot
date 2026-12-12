"""
Testes automáticos do servidor contra o simulador (não precisa de MT5 nem de rede).

    python3 test_server.py
"""

import os
import sys
import tempfile
import unittest
import random
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from trade_state import TradeState  # noqa: E402
TMP = tempfile.mkdtemp()
TOKEN = "t" * 32
os.environ.update(
    BROKER="mock", API_TOKEN=TOKEN, ALLOWED_SYMBOLS="USTEC", DRY_RUN="false",
    KILL_LOCK_FILE=os.path.join(TMP, "lock.json"),
)
os.chdir(TMP)  # o ficheiro de log fica fora da pasta do projeto

import test_env  # noqa: F401,E402  (neutraliza dotenv + baseline mock)
import execution_server as srv  # noqa: E402
import mock_mt5  # noqa: E402

H = {"X-API-Token": TOKEN}
GOOD = {"symbol": "USTEC", "action": "BUY", "stop_loss": 40, "take_profit": 150}

# The market calendar gate must not make the tests date-dependent:
# force "market open" for the test process only. Production code is unchanged.
import calendar_us as _cal  # noqa: E402
import execution_server as _srv_mod  # noqa: E402


def _force_market_open(_d):
    return None


_srv_mod.motivo_fechado = _force_market_open
_cal.motivo_fechado = _force_market_open


class ServerTests(unittest.TestCase):
    def setUp(self):
        mock_mt5.reset()
        srv.LOCK_FILE.unlink(missing_ok=True)
        srv.DRY_RUN = False
        srv.MAX_LOTS = 1.0
        srv.RISK_PER_TRADE_PCT = 0.5
        srv.MAX_DAILY_LOSS_PCT = 2.0
        srv.MAX_OPEN_POSITIONS = 1
        srv.MIN_RR = 3.0
        srv.AUTO_FLATTEN = False
        srv.API_TOKEN = TOKEN
        srv.ALLOWED_SYMBOLS = {"USTEC", "US100"}

        # Keep test idempotency data inside the temporary test directory.
        srv.TS = TradeState(db_path=os.path.join(TMP, "test_trade_state.db"))
        srv.TS._init_db()

        self.c = srv.app.test_client()

    def trade(self, **overrides):
        body = {**GOOD, **overrides}
        body = {k: v for k, v in body.items() if v is not None}
        if "signal_id" not in body:
            body["signal_id"] = f"test_sig_{random.randint(1000, 9999)}"
        return self.c.post("/execute_trade", json=body, headers=H)

    def assert_request_rejected_without_order(self, make_request, expected_status=400):
        with patch.object(mock_mt5, "order_send") as order_send:
            response = make_request()
            self.assertEqual(response.status_code, expected_status, response.get_json(silent=True))
            order_send.assert_not_called()
        return response

    # ---- segurança ----
    def test_sem_token_401(self):
        self.assertEqual(self.c.get("/status").status_code, 401)
        self.assert_request_rejected_without_order(
            lambda: self.c.post("/execute_trade", json=GOOD),
            expected_status=401,
        )

    def test_token_errado_401(self):
        r = self.c.get("/status", headers={"X-API-Token": "x" * 32})
        self.assertEqual(r.status_code, 401)

    def test_execute_trade_token_ausente_errado_e_correto(self):
        srv.DRY_RUN = True
        self.assert_request_rejected_without_order(
            lambda: self.c.post("/execute_trade", json={**GOOD, "signal_id": "missing_token"}),
            expected_status=401,
        )
        self.assert_request_rejected_without_order(
            lambda: self.c.post(
                "/execute_trade",
                json={**GOOD, "signal_id": "wrong_token"},
                headers={"X-API-Token": "x" * 32},
            ),
            expected_status=401,
        )
        with patch.object(mock_mt5, "order_send") as order_send:
            response = self.trade(signal_id="correct_token")
            self.assertEqual(response.status_code, 200, response.get_json())
            self.assertEqual(response.get_json()["status"], "dry_run")
            order_send.assert_not_called()

    def test_status_ok(self):
        r = self.c.get("/status", headers=H)
        self.assertEqual(r.status_code, 200)
        j = r.get_json()
        self.assertEqual(j["broker"], "mock")
        self.assertFalse(j["kill_switch_active"])

    # ---- validações ----
    def test_recusas(self):
        casos = {
            "RR abaixo de 3": dict(take_profit=80),
            "símbolo não permitido": dict(symbol="EURUSD"),
            "sem stop loss": dict(stop_loss=None),
            "sem take profit": dict(take_profit=None),
            "ação inválida": dict(action="HOLD"),
            "SL negativo": dict(stop_loss=-5),
            "SL abaixo da distância mínima": dict(stop_loss=1, take_profit=10),
        }
        for nome, ov in casos.items():
            with self.subTest(nome):
                self.assert_request_rejected_without_order(lambda ov=ov: self.trade(**ov))
        self.assertEqual(mock_mt5.positions_get(), ())

    def test_payload_nao_objeto_e_json_malformado(self):
        self.assert_request_rejected_without_order(
            lambda: self.c.post("/execute_trade", json=["USTEC", "BUY"], headers=H)
        )
        self.assert_request_rejected_without_order(
            lambda: self.c.post(
                "/execute_trade",
                data='{"symbol": "USTEC", "action": ',
                content_type="application/json",
                headers=H,
            )
        )

    def test_campos_obrigatorios_em_falta(self):
        missing_signal = {**GOOD}
        missing_symbol = {**GOOD, "signal_id": "missing_symbol"}
        missing_symbol.pop("symbol")
        missing_action = {**GOOD, "signal_id": "missing_action"}
        missing_action.pop("action")
        cases = {
            "signal_id": lambda: self.c.post("/execute_trade", json=missing_signal, headers=H),
            "symbol": lambda: self.c.post("/execute_trade", json=missing_symbol, headers=H),
            "action": lambda: self.c.post("/execute_trade", json=missing_action, headers=H),
            "stop_loss": lambda: self.trade(stop_loss=None),
            "take_profit": lambda: self.trade(take_profit=None),
        }
        for name, make_request in cases.items():
            with self.subTest(field=name):
                self.assert_request_rejected_without_order(make_request)

    def test_stop_loss_nao_finito_zero_ou_negativo(self):
        values = {
            "NaN": float("nan"),
            "+inf": float("inf"),
            "-inf": float("-inf"),
            "zero": 0,
            "negativo": -1,
        }
        for label, value in values.items():
            with self.subTest(stop_loss=label):
                self.assert_request_rejected_without_order(lambda value=value: self.trade(stop_loss=value))

    def test_take_profit_nao_finito_zero_ou_negativo(self):
        values = {
            "NaN": float("nan"),
            "+inf": float("inf"),
            "-inf": float("-inf"),
            "zero": 0,
            "negativo": -1,
        }
        for label, value in values.items():
            with self.subTest(take_profit=label):
                self.assert_request_rejected_without_order(lambda value=value: self.trade(take_profit=value))

    def test_lots_nao_finito_zero_negativo_ou_acima_do_limite(self):
        values = {
            "NaN": float("nan"),
            "+inf": float("inf"),
            "-inf": float("-inf"),
            "zero": 0,
            "negativo": -0.1,
            "acima de MAX_LOTS": srv.MAX_LOTS + 0.01,
        }
        for label, value in values.items():
            with self.subTest(lots=label):
                self.assert_request_rejected_without_order(lambda value=value: self.trade(lots=value))

    def test_configuracao_numerica_invalida_e_rejeitada(self):
        cases = {
            "RISK_PER_TRADE_PCT": (0, -0.1, float("nan"), float("inf"), float("-inf")),
            "MIN_RR": (0, -0.1, float("nan"), float("inf"), float("-inf")),
            "MAX_LOTS": (0, -0.1, float("nan"), float("inf"), float("-inf")),
            "MAX_DAILY_LOSS_PCT": (0, -0.1, float("nan"), float("inf"), float("-inf")),
            "MAX_OPEN_POSITIONS": (0, -1, float("nan"), float("inf"), float("-inf")),
        }
        valid_config = {
            "RISK_PER_TRADE_PCT": 0.5,
            "MIN_RR": 3.0,
            "MAX_LOTS": 1.0,
            "MAX_DAILY_LOSS_PCT": 2.0,
            "MAX_OPEN_POSITIONS": 1,
        }
        for name, values in cases.items():
            for value in values:
                with self.subTest(setting=name, value=value):
                    for config_name, valid_value in valid_config.items():
                        setattr(srv, config_name, valid_value)
                    setattr(srv, name, value)
                    with patch.object(mock_mt5, "order_send") as order_send:
                        with self.assertRaises(SystemExit):
                            srv._validate_config()
                        order_send.assert_not_called()

    # ---- execução ----
    def test_dry_run_nao_abre_posicao(self):
        srv.DRY_RUN = True
        r = self.trade()
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["status"], "dry_run")
        self.assertEqual(mock_mt5.positions_get(), ())

    def test_compra_com_sl_tp_corretos(self):
        r = self.trade()
        self.assertEqual(r.status_code, 200, r.get_json())
        j = r.get_json()
        self.assertEqual(j["status"], "success")
        self.assertAlmostEqual(j["price"] - j["sl"], 40, places=1)
        self.assertAlmostEqual(j["tp"] - j["price"], 150, places=1)
        self.assertEqual(len(mock_mt5.positions_get()), 1)

    def test_venda_com_sl_tp_corretos(self):
        j = self.trade(action="SELL").get_json()
        self.assertAlmostEqual(j["sl"] - j["price"], 40, places=1)
        self.assertAlmostEqual(j["price"] - j["tp"], 150, places=1)

    def test_tamanho_por_risco(self):
        srv.MAX_LOTS = 100.0
        j = self.trade(stop_loss=100, take_profit=300).get_json()
        # 0,5% de 50 000 = 250 USD; SL 100 pts a 1 USD/pt/lote -> 2,5 lotes
        self.assertAlmostEqual(j["lots"], 2.5, places=2)

    def test_limite_max_lots(self):
        self.assertEqual(self.trade().get_json()["lots"], 1.0)  # risco daria 6,25

    def test_lots_pedidos_nao_ultrapassam_risco(self):
        srv.MAX_LOTS = 100.0
        j = self.trade(stop_loss=100, take_profit=300, lots=50).get_json()
        self.assertAlmostEqual(j["lots"], 2.5, places=2)

    def test_segunda_posicao_recusada(self):
        self.assertEqual(self.trade().status_code, 200)
        self.assertEqual(self.trade().status_code, 409)

    def test_close_all(self):
        self.trade()
        r = self.c.post("/close_all", headers=H)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(mock_mt5.positions_get(), ())

    def test_stop_loss_fecha_posicao(self):
        self.trade()
        self.c.post("/mock/move", json={"points": -100}, headers=H)
        self.assertEqual(mock_mt5.positions_get(), ())
        self.assertLess(mock_mt5.account_info().balance, 50000)

    def test_take_profit_fecha_posicao(self):
        self.trade()
        self.c.post("/mock/move", json={"points": 200}, headers=H)
        self.assertEqual(mock_mt5.positions_get(), ())
        self.assertGreater(mock_mt5.account_info().balance, 50000)

    # ---- kill-switch ----
    def test_pnl_flutuante_no_status(self):
        self.trade()
        self.c.post("/mock/move", json={"points": -20}, headers=H)
        daily = self.c.get("/status", headers=H).get_json()["daily"]
        self.assertAlmostEqual(daily["floating"], -20, delta=1)
        self.assertEqual(daily["start_balance"], 50000)

    def test_kill_switch_dispara_e_persiste(self):
        srv.MAX_DAILY_LOSS_PCT = 0.05  # perda de ~40 USD = 0,08% do saldo
        self.trade()
        self.c.post("/mock/move", json={"points": -100}, headers=H)  # SL atingido
        r = self.trade()
        self.assertEqual(r.status_code, 423)
        self.assertTrue(srv.LOCK_FILE.exists())
        # mesmo com o limite normal, o bloqueio mantém-se até ao dia seguinte
        srv.MAX_DAILY_LOSS_PCT = 2.0
        self.assertEqual(self.trade().status_code, 423)
        self.assertTrue(self.c.get("/status", headers=H).get_json()["kill_switch_active"])

    def test_kill_switch_nao_dispara_com_perda_pequena(self):
        self.trade()
        self.c.post("/mock/move", json={"points": -100}, headers=H)
        self.assertFalse(self.c.get("/status", headers=H).get_json()["kill_switch_active"])

    def test_auto_flatten(self):
        srv.MAX_DAILY_LOSS_PCT = 0.03
        srv.AUTO_FLATTEN = True
        self.trade()
        self.c.post("/mock/move", json={"points": -30}, headers=H)  # perda flutuante ~30 USD
        self.c.get("/status", headers=H)
        self.assertEqual(mock_mt5.positions_get(), ())


if __name__ == "__main__":
    unittest.main(verbosity=2)
