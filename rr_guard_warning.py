# -*- coding: utf-8 -*-
"""rr_guard_warning.py -- aviso no arranque quando o MIN_RR mata a estrategia.

PORQUE EXISTE
    The rejection log makes an R:R rejection visible only after each
    signal dies. With MIN_RR set too high, the practical result is 100%
    rejections: the bot looks like it is running and places no trades.

    Este modulo poe o problema no log DE ARRANQUE, uma vez, em voz alta, antes
    de o primeiro sinal ser avaliado:

        AVISO_RISCO MIN_RR=3.00 (fonte=env) > maximo R:R medido 2.0000 em 4
        sinais recentes -> NENHUM sinal desta estrategia vai passar o filtro R:R.

    O servidor arranca na mesma. Isto NAO e um travao -- e para nao ser
    silencioso. Bloquear o arranque por causa disto seria trocar um silencio
    por um servico em baixo, e o `.env` e do utilizador, nao do codigo.

DE ONDE VEM O "MAXIMO MEDIDO"
    Da mesma fonte que ja existe: o ledgers de rejeicoes (`rejeicoes.jsonl`),
    campo `rr_medido`. Nao ha aqui nenhum numero inventado nem nenhuma tabela
    de referencia embutida.

    Detalhe que importa: quando o MIN_RR esta ALTO DEMAIS, o ledger de
    rejeicoes passa a conter TODOS os sinais avaliados (porque todos foram
    rejeitados) e o maximo e fiavel. Quando esta baixo demais, o ledger so tem
    a cauda rejeitada e o maximo fica SUBESTIMADO -- ou seja, o erro possivel
    e um falso negativo (nao avisar), nunca um falso alarme. Essa e a direccao
    segura.

    Se o historico for insuficiente, o aviso DIZ ISSO e nao inventa um maximo.

REGRA
    Nunca pode fazer falhar o arranque. Toda a funcao publica engole excepcoes
    e devolve um dicionario com o que conseguiu apurar.
"""
from __future__ import annotations

import json
import logging
import math
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Quantos sinais rejeitados sao precisos para o maximo ser considerado fiavel.
# Abaixo disto nao se afirma um maximo -- diz-se que nao se sabe.
MIN_AMOSTRAS = 2  # uma amostra e um ponto; duas rejeicoes ja limitam o maximo por cima

# Janela de "sinais recentes". Um MIN_RR contra um maximo de ha um ano nao
# diz nada sobre a distribuicao de hoje.
JANELA_DIAS = 30

_log = logging.getLogger(__name__)


# --------------------------------------------------------------------------- #
# Leitura do historico
# --------------------------------------------------------------------------- #
def _caminho_ledger() -> Path:
    """O mesmo ficheiro que o rejection_log usa por omissao."""
    explicit = os.getenv("REJECTION_LOG_FILE")
    if explicit:
        return Path(explicit)
    try:  # se o rejection_log estiver importavel, nao duplicar a regra
        from rejection_log import _caminho as _caminho_rej  # type: ignore

        return Path(_caminho_rej())
    except Exception:
        return Path(__file__).with_name("rejeicoes.jsonl")


def _parse_ts(valor):
    if not isinstance(valor, str):
        return None
    texto = valor.strip().replace("Z", "+00:00")
    try:
        d = datetime.fromisoformat(texto)
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d


def _rr(valor):
    """Devolve o R:R como float finito, ou None se o campo nao servir."""
    try:
        f = float(valor)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def amostras_recentes(caminho=None, janela_dias=None, agora=None) -> list:
    """R:R medidos nos sinais rejeitados dentro da janela. Nunca lanca.

    Devolve lista de floats (pode vir vazia). Linhas ilegiveis sao ignoradas --
    um ledger com uma linha truncada por um crash nao pode esconder as outras.
    """
    janela = JANELA_DIAS if janela_dias is None else janela_dias
    agora = agora or datetime.now(timezone.utc)
    limite = agora - timedelta(days=janela)
    p = Path(caminho) if caminho is not None else _caminho_ledger()

    if not p.exists():
        return []

    out = []
    try:
        with open(p, "r", encoding="utf-8", errors="replace") as f:
            for linha in f:
                linha = linha.strip()
                if not linha:
                    continue
                try:
                    o = json.loads(linha)
                except Exception:
                    continue
                if not isinstance(o, dict):
                    continue
                r = _rr(o.get("rr_medido"))
                if r is None:
                    continue
                ts = _parse_ts(o.get("ts"))
                # Sem timestamp, conta -- e melhor incluir do que perder o sinal.
                if ts is not None and ts < limite:
                    continue
                out.append(r)
    except Exception as e:  # disco, permissoes, encoding
        _log.warning("rr_guard_warning: nao consegui ler %s (%s)", p, e)
        return []
    return out


# --------------------------------------------------------------------------- #
# Avaliacao
# --------------------------------------------------------------------------- #
def avaliar(min_rr, fonte, caminho=None, janela_dias=None, min_amostras=None, agora=None) -> dict:
    """Decide se o MIN_RR efectivo bloqueia a distribuicao. Nunca lanca."""
    min_amostras = MIN_AMOSTRAS if min_amostras is None else min_amostras
    janela = JANELA_DIAS if janela_dias is None else janela_dias

    res = {
        "min_rr": min_rr,
        "min_rr_fonte": fonte,
        "n_amostras": 0,
        "max_rr": None,
        "amostras_suficientes": False,
        "bloqueia_tudo": False,
        "janela_dias": janela,
        "min_amostras": min_amostras,
        "mensagem": "",
    }

    try:
        amostras = amostras_recentes(caminho=caminho, janela_dias=janela, agora=agora)
        res["n_amostras"] = len(amostras)
        res["amostras_suficientes"] = len(amostras) >= min_amostras

        if res["amostras_suficientes"]:
            maximo = max(amostras)
            res["max_rr"] = maximo
            res["bloqueia_tudo"] = float(min_rr) > maximo
            if res["bloqueia_tudo"]:
                res["mensagem"] = (
                    "AVISO_RISCO: MIN_RR=%.2f (fonte=%s) > maximo R:R medido %.4f "
                    "em %d sinais dos ultimos %d dias -> NENHUM sinal desta estrategia "
                    "vai passar o filtro R:R. O servidor arranca, mas nao vai negociar "
                    "nada enquanto o MIN_RR nao descer abaixo de %.4f. Cada rejeicao "
                    "fica registada em rejeicoes.jsonl (rr_medido/min_rr)."
                    % (min_rr, fonte, maximo, len(amostras), janela, maximo)
                )
            else:
                res["mensagem"] = (
                    "MIN_RR=%.2f (fonte=%s) permite a distribuicao observada: maximo "
                    "R:R medido %.4f em %d sinais dos ultimos %d dias."
                    % (min_rr, fonte, maximo, len(amostras), janela)
                )
        else:
            res["mensagem"] = (
                "AVISO_RISCO: MIN_RR=%.2f (fonte=%s) mas historico de R:R INSUFICIENTE "
                "(%d amostras < %d exigidas na janela de %d dias): nao e possivel "
                "calcular o maximo medido, logo nao sei dizer se o filtro bloqueia a "
                "distribuicao. Verifique rejeicoes.jsonl."
                % (min_rr, fonte, len(amostras), min_amostras, janela)
            )
    except Exception as e:  # nunca propagar
        res["mensagem"] = "AVISO_RISCO: avaliacao do MIN_RR falhou (%s)." % e
        _log.warning("rr_guard_warning: avaliar falhou: %s", e)

    return res


def verificar_min_rr_no_arranque(min_rr=None, fonte=None, logger=None) -> dict:
    """Ponto de entrada chamado no arranque do servidor. Nunca lanca.

    Sem argumentos, le MIN_RR e MIN_RR_FONTE do proprio execution_server
    (que ja os resolveu do ambiente), para nao haver uma segunda leitura do
    .env que pudesse divergir da que o processo realmente usou.
    """
    log = logger or _log
    try:
        if min_rr is None or fonte is None:
            mod = __import__("execution_server")
            min_rr = getattr(mod, "MIN_RR", min_rr)
            fonte = getattr(mod, "MIN_RR_FONTE", fonte) or "desconhecida"
        res = avaliar(min_rr, fonte)
        try:
            if res.get("bloqueia_tudo"):
                log.error(res["mensagem"])
            elif res.get("amostras_suficientes"):
                log.info(res["mensagem"])
            else:
                log.warning(res["mensagem"])
        except Exception:
            pass
        return res
    except Exception as e:
        try:
            log.warning("rr_guard_warning: verificacao no arranque falhou: %s", e)
        except Exception:
            pass
        return {"erro": str(e)}


__all__ = ["avaliar", "amostras_recentes", "verificar_min_rr_no_arranque",
           "MIN_AMOSTRAS", "JANELA_DIAS"]
