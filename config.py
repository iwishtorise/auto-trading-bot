"""Configuração explícita do broker e das travas.

Duas decisões de desenho, ambas deliberadas:
  * `load_dotenv(override=False)`: a shell ganha ao .env, para se poder forçar
    simulação sem editar o ficheiro (e voltar atrás sem o editar outra vez).
  * erros de configuração são `ConfigError`, nunca `sys.exit` — a mensagem traz a
    combinação válida, porque o arranque não pode morrer em silêncio.

Notas de conformidade com o código que já existe (verificadas hoje em
`execution_server.py`):
  * a variável real chama-se `PHASE2_FORCE_SIMULATION`, não `PHASE2`;
  * `PHASE2_FORCE_SIMULATION=1` força o SIMULADOR independentemente de `BROKER`,
    ou seja, com 1 NUNCA há trade em conta demo - é o contrário do que se pode
    pensar à procura de "ligar a geração de sinais";
  * o portão do servidor exige a string literal `I_UNDERSTAND_REAL_TRADING` em
    `CONFIRM_REAL_BROKER`, não `true`. Aqui valida-se exatamente o que o servidor
    exige, para as duas camadas não discordarem.
"""

import os
from dataclasses import dataclass

from dotenv import load_dotenv

# override=False -> uma variável da shell vence o .env.
load_dotenv(override=False)

CONFIRM_VALUE = "I_UNDERSTAND_REAL_TRADING"
VALID_BROKERS = ("sim", "mock", "mt5")


class ConfigError(RuntimeError):
    """Configuração inválida. Falha alto e cedo, com a razão à vista."""


@dataclass(frozen=True)
class BrokerConfig:
    broker: str
    dry_run: bool
    confirm_real_broker: bool
    phase2_force_simulation: int
    min_rr: float
    source: str = "env"


def _flag(name: str, default: str = "false") -> bool:
    return os.getenv(name, default).strip().lower() in ("1", "true", "yes", "on")


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name, str(default)).strip()
    try:
        return int(raw)
    except ValueError:
        raise ConfigError("Variável %s=%r não é um inteiro." % (name, raw))


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name, str(default)).strip()
    try:
        value = float(raw)
    except ValueError:
        raise ConfigError("Variável %s=%r não é um número." % (name, raw))
    if value != value or value in (float("inf"), float("-inf")):
        raise ConfigError("Variável %s=%r não é finita." % (name, raw))
    return value


def load_broker_config() -> BrokerConfig:
    """Valida a matriz de combinações. Não abre ligações nem importa broker."""
    broker = os.getenv("BROKER", "sim").strip().lower()
    dry_run = _flag("DRY_RUN", "true")
    confirm_raw = os.getenv("CONFIRM_REAL_BROKER", "").strip()
    confirm_real = confirm_raw == CONFIRM_VALUE
    phase2 = _env_int("PHASE2_FORCE_SIMULATION", 1)
    min_rr = _env_float("MIN_RR", 3.0)

    if broker not in VALID_BROKERS:
        raise ConfigError(
            "BROKER=%r inválido.\n"
            "  Valores aceites: 'sim'|'mock' (simulador) | 'mt5' (MetaTrader5 real/demo).\n"
            "  Nada foi iniciado." % broker)

    if min_rr < 1.0:
        raise ConfigError(
            "MIN_RR=%s is below 1.0 — target shorter than stop, by construction.\n"
            "  Review the value before starting. Nothing was started." % min_rr)

    if broker == "mt5":
        if phase2 == 1:
            raise ConfigError(
                "Combinação contraditória: BROKER=mt5 com PHASE2_FORCE_SIMULATION=1.\n"
                "  PHASE2_FORCE_SIMULATION=1 força o SIMULADOR e ignora o BROKER, portanto\n"
                "  não há qualquer ordem na conta demo.\n"
                "  Para DEMO real: PHASE2_FORCE_SIMULATION=0 BROKER=mt5 DRY_RUN=false\n"
                "                    CONFIRM_REAL_BROKER=%s\n"
                "  Para simulador:  PHASE2_FORCE_SIMULATION=1 (ou BROKER=sim)\n"
                "  Nada foi iniciado." % CONFIRM_VALUE)
        if dry_run:
            raise ConfigError(
                "Combinação inválida: BROKER=mt5 com DRY_RUN=true.\n"
                "  O MT5 não tem modo seco: a trava é DRY_RUN=false explícito.\n"
                "  Para simular sem broker: BROKER=sim DRY_RUN=true\n"
                "  Para testar em DEMO:     BROKER=mt5 DRY_RUN=false "
                "CONFIRM_REAL_BROKER=%s\n"
                "  Nada foi iniciado. Corrija o .env ou exporte as variáveis na shell."
                % CONFIRM_VALUE)
        if not confirm_real:
            raise ConfigError(
                "Combinação inválida: BROKER=mt5 exige CONFIRM_REAL_BROKER=%s.\n"
                "  Recebido %r. Esta trava existe porque o MT5 pode estar ligado a uma\n"
                "  conta REAL. Confirma primeiro que a conta em uso é DEMO.\n"
                "  Nada foi iniciado." % (CONFIRM_VALUE, confirm_raw))

    return BrokerConfig(broker=broker, dry_run=dry_run, confirm_real_broker=confirm_real,
                        phase2_force_simulation=phase2, min_rr=min_rr)


def describe(cfg: BrokerConfig) -> str:
    modo = ("SIMULADOR (mock_mt5)" if cfg.phase2_force_simulation == 1 or cfg.broker in ("sim", "mock")
            else "MT5 real%s" % ("" if not cfg.confirm_real_broker else " (confirmado)"))
    return ("broker=%s | dry_run=%s | phase2_force_simulation=%d | min_rr=%.2f | modo=%s"
            % (cfg.broker, cfg.dry_run, cfg.phase2_force_simulation, cfg.min_rr, modo))


if __name__ == "__main__":
    try:
        c = load_broker_config()
    except ConfigError as exc:
        print("ConfigError:\n%s" % exc)
        raise SystemExit(1)
    print(c)
    print(describe(c))
