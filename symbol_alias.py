# -*- coding: utf-8 -*-
"""symbol_alias.py -- nome canónico dos símbolos do índice neste terminal.

PORQUE EXISTE
    On many MT5 terminals the Nasdaq 100 index trades as `US100`, while `USTEC`,
    `NAS100` and `USATECH` do not exist. This module maps those common names
    to `US100` so a misnamed request is normalized instead of failing silently.
    Um pedido com nome errado passava a allowlist e morria na pesquisa de
    simbolo -- o resultado e uma recusa muda, a classe de bug do "nao executou
    e ninguem sabe por que".

REGRAS
    - Normalizar e uma substituicao de NOME, nunca de risco: nao altera lote,
      stop, alvo nem magias. Devolve sempre (nome, alias|None).
    - Simbolos que nao estao na tabela passam intactos (EURUSD, [DJI30], ...).
    - Modulo puro: sem MT5, sem flask, sem rede. Testavel nos dois ambientes.
"""
from __future__ import annotations

ALIAS_PAR_CANONICO = {
    "USTEC": "US100",
    "NAS100": "US100",
    "USATECH": "US100",
}

# Nomes que o terminal tem, medidos. Nada aqui e opiniao.
CANONICOS_MEDIDOS = ("EURUSD", "US100", "[DJI30]", "#NDX1")


def normalizar(symbol):
    """Devolve (nome_canonico, alias_original_se_houveve_senao_None)."""
    if not isinstance(symbol, str):
        return symbol, None
    limpo = symbol.strip()
    canonico = ALIAS_PAR_CANONICO.get(limpo.upper(), limpo)
    return (canonico, limpo) if canonico != limpo else (limpo, None)


def motivo_recusa(symbol, allowlist):
    """Motivo legivel para um simbolo nao aceite. None = aceite.

    A diferenca importa: 'nao permitido' e 'nao existe no terminal' sao
    diagnostico differente e o segundo nao se resolve com .env.
    """
    if symbol in allowlist:
        return None
    alias = ALIAS_PAR_CANONICO.get(str(symbol).strip().upper())
    if alias and alias in allowlist:
        return "simbolo %s renomeado para %s (o terminal nao tem %s)" % (symbol, alias, symbol)
    return "simbolo %s fora da allowlist" % symbol
