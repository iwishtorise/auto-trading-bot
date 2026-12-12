# -*- coding: utf-8 -*-
"""risk_defaults.py -- FONTE UNICA dos defaults de risco.

PORQUE EXISTE
    Antes desta correcao havia tres valores diferentes para o mesmo travão:
        execution_server.py, config.py and the README disagreed on the
        MIN_RR default. The effect was real: a too-high default rejects
        every signal before it can be evaluated.

    Agora ha UM numero. Quem quiser mudar o default muda aqui e mais nada.
    O valor efectivo continua a vir do ambiente (MIN_RR no .env); este ficheiro
    so define o que se usa quando a variavel nao existe.

REGRA
    Nao acrescentar aqui valores "por estrategia". Um default e um piso de
    seguranca, nao uma politica. A politica vive no .env, que e do utilizador.
"""

# Piso de seguranca do racio alvo/stop. Alinhado com o que a config ja definia.
# Abaixo de 1.0 o alvo e mais curto que o stop por construcao -- config.py recusa.
DEFAULT_MIN_RR = 1.5

# Restantes defaults de risco, para o README e o servidor lerem o mesmo numero.
DEFAULT_RISK_PER_TRADE_PCT = 0.5
DEFAULT_MAX_DAILY_LOSS_PCT = 2.0
DEFAULT_MAX_LOTS = 1.0
DEFAULT_MAX_OPEN_POSITIONS = 1
