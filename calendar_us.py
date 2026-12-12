"""Calendario de mercado US (NYSE) — fonte unica, usada pelas duas portas.

Regras:
- fim de semana -> fechado;
- feriado conhecido -> fechado;
- ANO DESCONHECIDO -> FECHADO (fail-closed). Obriga a actualizar a lista em vez
  de operar as cegas num calendario que nao conhece.
"""
from datetime import date

FERIADOS_US = {
    2026: {(1, 1), (1, 19), (2, 16), (4, 3), (5, 25), (6, 19),
           (7, 3), (9, 7), (11, 11), (11, 26), (12, 25)},
    2027: {(1, 1), (1, 18), (2, 15), (3, 26), (5, 31), (6, 18),
           (7, 5), (9, 6), (11, 11), (11, 25), (12, 24)},
}

ANOS_CONHECIDOS = frozenset(FERIADOS_US)


def motivo_fechado(d: date):
    """None se o mercado esta aberto; string com o motivo se esta fechado."""
    if d.year not in ANOS_CONHECIDOS:
        return "ano %d fora do calendario conhecido (fail-closed)" % d.year
    if d.weekday() >= 5:
        return "fim de semana"
    if (d.month, d.day) in FERIADOS_US[d.year]:
        return "feriado NYSE"
    return None


def mercado_aberto(d: date) -> bool:
    return motivo_fechado(d) is None
