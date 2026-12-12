# -*- coding: utf-8 -*-
"""rejection_log.py -- registo auditavel das AVALIACOES do gate de R:R.

PORQUE EXISTE
    Uma rejeicao por R:R era um silencio: o servidor devolvia 400 com uma frase
    e nao ficava rasto nenhum. Numa amostra de demo isso e grave -- nao se
    consegue distinguir "o sinal nao prestava" de "o travao estava mal posto",
    e foi exactamente assim que o MIN_RR=2.5 chumbou 100% dos sinais sem que
    ninguem visse o numero.

O QUE GRAVA
    Duas classes de evento no MESMO ficheiro append-only, uma linha JSON cada:
      registar_rejeicao(...)  -> {"motivo": "...", ...}   (o gate disse nao)
      registar_avaliacao(...) -> {"resultado": "...", ...} (o ciclo completo:
                                 rr_aceite, rr_recusado_a_jusante)
    Sem o aceite no ledger so se ve os rejeitados, e a amostra fica enviesada:
    "0 aceites em N avaliacoes" e literalmente indistinguivel de "N rejeicoes".

    O ficheiro e configuravel por REJECTION_LOG_FILE; por omissao fica ao lado
    do servidor, como o kill_switch.lock.json.

REGRA
    Este modulo NUNCA pode fazer falhar um pedido. Se a escrita rebentar
    (disco cheio, permissao), engole o erro e devolve False -- mas o chamador
    continua. Perder uma linha de log e mau; derrubar o servidor por causa
    dela e pior.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

_DEFAULT = Path(__file__).with_name("rejeicoes.jsonl")


def _caminho() -> Path:
    return Path(os.getenv("REJECTION_LOG_FILE") or _DEFAULT)


def _escrever(linha: dict) -> bool:
    try:
        with open(_caminho(), "a", encoding="utf-8") as f:
            f.write(json.dumps(linha, ensure_ascii=False, sort_keys=True) + "\n")
        return True
    except Exception:
        return False


def _agora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def registar_rejeicao(motivo: str, **campos) -> bool:
    """Acrescenta uma linha ao ledger de rejeicoes. Nunca lanca.

    motivo: etiqueta curta e estavel (ex: "RR_ABAIXO_DO_MINIMO").
    campos: tudo o que ajude a auditar depois (rr_medido, min_rr, symbol, ...).
    """
    linha = {"ts": _agora(), "motivo": motivo}
    linha.update(campos)
    return _escrever(linha)


def registar_avaliacao(resultado: str, motivo: str | None = None, **campos) -> bool:
    """Regista o desfecho de uma avaliacao que PASSOU o gate de R:R.

    resultado: "rr_aceite" (gate passado) ou "rr_recusado_a_jusante" (o gate
               deixou passar mas algo a valle travou a ordem).
    motivo:    porque foi recusado a jusante (SEM_LIGACAO_MT5, KILL_SWITCH_ATIVO).
               Em "rr_aceite" fica ausente -- nao se inventa campo vazio.

    Nunca lanca: ver REGRA acima.
    """
    linha = {"ts": _agora(), "resultado": resultado}
    if motivo:
        linha["motivo"] = motivo
    linha.update(campos)
    return _escrever(linha)
