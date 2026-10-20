"""`app.config.settings` se instancia a nivel de módulo (fail-fast real,
ver docstring de `app/config.py`) — así que CUALQUIER test que importe,
directa o indirectamente, un módulo que haga `from app.config import
settings` necesita `DATABASE_URL`/`QUICKCITA_MASTER_KEY` ya en el entorno
ANTES de esa importación. `tests/test_config.py` ya seteaba esto para sí
mismo, pero solo protegía su propio archivo — en cuanto el orden de
colección de pytest trae otro módulo primero (p. ej.
`tests/test_alerting.py`, que importa `infrastructure.alerting` ->
`app.config`), la importación revienta. `conftest.py` se importa ANTES de
cualquier test module, así que este es el único lugar correcto para
sentar esta base una sola vez para toda la suite.

Valores dummy, nunca reales: cada test que necesite un valor concreto de
`Settings` construye su propia instancia (ver `tests/test_config.py`) en
vez de depender de este singleton.
"""

from __future__ import annotations

import base64
import os

os.environ.setdefault(
    "DATABASE_URL", "postgresql+asyncpg://user:pass@localhost:5432/dummy"
)
os.environ.setdefault(
    "QUICKCITA_MASTER_KEY", base64.b64encode(os.urandom(32)).decode()
)
