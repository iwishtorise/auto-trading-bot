"""Gate de anomalias: bloqueio automatico de novas ordens.

Modulo puro (sem I/O, sem estado global), pensado para ser chamado antes de
cada ordem. Nao esta ligado ao execution_server.py: a integracao e uma linha
e fica pendente de autorizacao explicita.

Uso:
    from risk_gate import MarketContext, evaluate
    allowed, reasons = evaluate(MarketContext(equity=..., day_start_equity=...))
"""

from dataclasses import dataclass


@dataclass
class MarketContext:
    equity: float
    day_start_equity: float
    max_daily_loss_pct: float = 2.0

    consecutive_losses: int = 0
    max_consecutive_losses: int = 4

    atr: float = 0.0
    atr_median: float = 0.0
    vol_spike_mult: float = 3.0

    spread_bps: float = 0.0
    spread_median_bps: float = 0.0
    spread_spike_mult: float = 3.0

    last_bar_age_s: float = 0.0
    bar_seconds: float = 300.0
    max_stale_bars: float = 3.0

    trades_last_hour: int = 0
    max_trades_per_hour: int = 6

    open_positions: int = 0
    max_open_positions: int = 1

    equity_dd_pct: float = 0.0
    max_equity_dd_pct: float = 15.0


def evaluate(ctx: MarketContext) -> tuple[bool, list[str]]:
    """Devolve (permitido, lista_de_motivos). Lista vazia = permitido."""
    reasons: list[str] = []

    if ctx.equity <= 0:
        return False, ["equity nao positiva"]

    if ctx.day_start_equity > 0:
        daily_loss_pct = (1.0 - ctx.equity / ctx.day_start_equity) * 100.0
        if daily_loss_pct >= ctx.max_daily_loss_pct:
            reasons.append(
                f"perda diaria {daily_loss_pct:.3f}% >= limite {ctx.max_daily_loss_pct}%"
            )

    if ctx.consecutive_losses >= ctx.max_consecutive_losses:
        reasons.append(
            f"{ctx.consecutive_losses} perdas seguidas >= {ctx.max_consecutive_losses}"
        )

    if ctx.atr_median > 0 and ctx.atr > ctx.vol_spike_mult * ctx.atr_median:
        reasons.append(
            f"pico de volatilidade: ATR {ctx.atr:.6g} > {ctx.vol_spike_mult}x mediana {ctx.atr_median:.6g}"
        )

    if ctx.spread_median_bps > 0 and ctx.spread_bps > ctx.spread_spike_mult * ctx.spread_median_bps:
        reasons.append(
            f"spread anormal: {ctx.spread_bps:.2f}bps > {ctx.spread_spike_mult}x mediana {ctx.spread_median_bps:.2f}bps"
        )

    if ctx.bar_seconds > 0 and ctx.last_bar_age_s > ctx.max_stale_bars * ctx.bar_seconds:
        reasons.append(
            f"dados parados: ultima barra ha {ctx.last_bar_age_s:.0f}s "
            f"(> {ctx.max_stale_bars}x {ctx.bar_seconds:.0f}s)"
        )

    if ctx.trades_last_hour >= ctx.max_trades_per_hour:
        reasons.append(
            f"{ctx.trades_last_hour} ordens na ultima hora >= {ctx.max_trades_per_hour}"
        )

    if ctx.open_positions >= ctx.max_open_positions:
        reasons.append(
            f"{ctx.open_positions} posicoes abertas >= {ctx.max_open_positions}"
        )

    if ctx.equity_dd_pct >= ctx.max_equity_dd_pct:
        reasons.append(
            f"drawdown de {ctx.equity_dd_pct:.2f}% >= {ctx.max_equity_dd_pct}%"
        )

    return (len(reasons) == 0, reasons)


def _selftest() -> int:
    base = dict(equity=100000.0, day_start_equity=100000.0)
    cases = []

    allowed, reasons = evaluate(MarketContext(**base))
    cases.append(("contexto normal permite", allowed and not reasons))

    allowed, reasons = evaluate(MarketContext(**{**base, "equity": 97000.0}))
    cases.append(("perda diaria 3% bloqueia", not allowed and any("perda diaria" in r for r in reasons)))

    allowed, reasons = evaluate(MarketContext(**{**base, "consecutive_losses": 4}))
    cases.append(("4 perdas seguidas bloqueia", not allowed and any("perdas seguidas" in r for r in reasons)))

    allowed, reasons = evaluate(MarketContext(**{**base, "atr": 400.0, "atr_median": 100.0}))
    cases.append(("pico de volatilidade bloqueia", not allowed and any("volatilidade" in r for r in reasons)))

    allowed, reasons = evaluate(MarketContext(**{**base, "spread_bps": 30.0, "spread_median_bps": 5.0}))
    cases.append(("spread anormal bloqueia", not allowed and any("spread" in r for r in reasons)))

    allowed, reasons = evaluate(MarketContext(**{**base, "last_bar_age_s": 2000.0, "bar_seconds": 300.0}))
    cases.append(("dados parados bloqueiam", not allowed and any("parados" in r for r in reasons)))

    allowed, reasons = evaluate(MarketContext(**{**base, "trades_last_hour": 6}))
    cases.append(("limite de ordens/hora bloqueia", not allowed and any("ultima hora" in r for r in reasons)))

    allowed, reasons = evaluate(MarketContext(**{**base, "open_positions": 1}))
    cases.append(("posicao aberta bloqueia", not allowed and any("posicoes abertas" in r for r in reasons)))

    allowed, reasons = evaluate(MarketContext(**{**base, "equity_dd_pct": 16.0}))
    cases.append(("drawdown excessivo bloqueia", not allowed and any("drawdown" in r for r in reasons)))

    allowed, reasons = evaluate(MarketContext(**{**base, "atr_median": 0.0, "spread_median_bps": 0.0}))
    cases.append(("medianas ausentes nao bloqueiam", allowed))

    fails = 0
    for name, ok in cases:
        print(f"  [{'PASS' if ok else 'FALHA'}] {name}")
        fails += 0 if ok else 1
    print(f"\n{len(cases) - fails}/{len(cases)} testes passaram.")
    return 1 if fails else 0


if __name__ == "__main__":
    import sys

    if "--selftest" in sys.argv:
        raise SystemExit(_selftest())
    raise SystemExit("uso: python risk_gate.py --selftest")
