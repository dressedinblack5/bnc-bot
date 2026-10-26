# bnc-bot

Bot de trading **spot** para Binance, autocontenido, escrito en Python. Toma lo mejor de los
proyectos open-source más serios del rubro (ver *De dónde sale el diseño*) y lo deja en ~700
líneas legibles en vez de 500.000.

Modos: `check` (mirar), `backtest` (medir), `walkforward` (medir en tramos), `trade` (operar,
con dry-run por defecto). Los datos verificados sobre Binance, régimen y validación están en
[AGENTS.md](AGENTS.md); este README es la guía práctica.

---

## Advertencia honesta (leer antes de tocar dinero)

1. **"El bot más rentable" no existe.** En GitHub los repos se miden por estrellas, no por
   ganancias. Las estrellas indican mantenimiento y calidad de código, **no** rentabilidad.
   Cualquier repo que se anuncie como "más rentable" está haciendo marketing. Ningún repo
   puede demostrar ganancias pasadas ni futuras.
2. **La rentabilidad no está en el bot, está en la estrategia + la ejecución + las comisiones
   + la gestión de riesgo.** El código es la parte fácil.
3. **El asesino número uno es el overfitting.** Una estrategia con muchos parámetros ajustados
   a datos históricos *siempre* se ve rentable en el backtest y pierde en vivo. Este bot trae
   pocos parámetros y filtros de régimen por eso, no por falta de ideas.
4. **Las comisiones y el slippage matan el scalping.** Con 0.1% de comisión por lado, cada ida
   y vuelta cuesta ~0.2% + slippage. Las estrategias de alta frecuencia necesitan ganar eso
   *antes* de empezar. Por eso el bot opera en temporalidades altas (1h por defecto). En spot
   Binance cobra 0.10% maker **y** taker (sin diferencia), así que la palanca no es el tipo de
   orden sino **hacer menos operaciones**; con BNB se descuenta 25% (spot) o 10% (futuros).
5. **El backtest no es el futuro.** Resultados históricos de un par en un mercado alcista no
   dicen nada sobre el próximo mes.
6. **Empezá en testnet/dry-run.** Por defecto `dry_run: true` y `testnet: true`. El modo live
   está **doblemente bloqueado**: hace falta el flag `--live` *y* `dry_run: false` en el
   config *y* una API key cargada. Si falta cualquiera de las tres, aborta.
7. **API keys solo con permiso de TRADING. Nunca habilitar retiro.** Ver `.env.example`.

Esta herramienta es educativa. Podés perder todo el capital que le pongas.

---

## Instalación

```bash
python3 -m venv .venv
.venv/bin/pip install -e .
```

Verificar que todo funciona (sin red, sintético):

```bash
.venv/bin/python tests/test_bot.py   # chequeos rápidos
.venv/bin/python -m pytest -q        # lo mismo vía pytest
```

---

## Uso

### 1. `check` — mirar el mercado sin operar

Trae velas públicas de producción y muestra indicadores y señales de la última vela cerrada.

```bash
.venv/bin/python bot.py check --pairs BTC/USDT ETH/USDT --timeframe 1h
```

### 2. `backtest` — medir la estrategia

Sin lookahead: la señal de la vela anterior se ejecuta al **open** de la vela siguiente; el
stop se evalúa con el **low** y el take-profit con el **high** de la vela.

```bash
.venv/bin/python bot.py backtest --pairs BTC/USDT ETH/USDT --limit 3000
```

Devuelve por par: trades, winrate, PnL en USDT, retorno %, drawdown máximo, retorno medio por
trade, **buy & hold** (comprar y no hacer nada) y el desglose de motivos de salida.

> Compará siempre contra `buy_hold_pct`. Si el bot no le gana a comprar y esperar, no sirve.

### 3. `walkforward` — ¿funciona en todos los tramos o solo en uno?

Parte la historia en tramos contiguos y corre el mismo replay en cada uno. No hay parámetros
que reentrenar: lo que se mide es si la MISMA estrategia gana en varios tramos distintos. Un
solo tramo bueno y tres malos es la firma clásica del overfitting.

```bash
.venv/bin/python bot.py walkforward --pairs BTC/USDT ETH/USDT --limit 3000 --folds 4
```

Resultado real (BTC/ETH 1h, 999 velas, 2026-09): media ≈0%, 1/4 y 0/4 tramos positivos, 3 trades
en total. Traducción honesta: la estrategia **casi no opera** y lo que opera no le gana a
comprar y esperar. Ese es el valor del comando: te lo dice antes de arriesgar dinero.

Podés medir cualquier estrategia del registro con `--strategy`:

```bash
.venv/bin/python bot.py backtest    --strategy RangeRSI --limit 5000
.venv/bin/python bot.py walkforward --strategy RangeRSI --limit 5000 --folds 4
```

### 4. `trade` — operar (dry-run por defecto)

```bash
.venv/bin/python bot.py trade --once    # un solo ciclo
.venv/bin/python bot.py trade           # loop continuo (poll_seconds)
```

En dry-run simula la cartera y persiste el estado en `state.json` (escritura atómica). Al
reiniciar retoma las posiciones abiertas.

### 5. Pasar a live (no recomendado hasta entender el punto 1)

```bash
cp .env.example .env        # cargar BINANCE_API_KEY / BINANCE_API_SECRET (solo trading)
# editar config.json: "dry_run": false   (y dejar "testnet": true hasta estar seguro)
.venv/bin/python bot.py trade --live
```

---

## Configuración (`config.json`)

| Clave | Default | Qué hace |
|---|---|---|
| `exchange` / `market_type` | `binance` / `spot` | Exchange y mercado |
| `testnet` | `true` | Enruta **órdenes** al sandbox. Los datos de mercado siempre son de producción |
| `dry_run` | `true` | Simula todo; no manda órdenes |
| `pairs` | `BTC/USDT`, `ETH/USDT` | Pares a operar |
| `timeframe` | `1h` | Temporalidad de las velas |
| `strategy` / `strategy_params` | `TrendATR` / defaults | Estrategia (`TrendATR` o `RangeRSI`) y parámetros tuneables |
| `strategy_params.exit_mode` | `ema_cross` | Salida: `ema_cross`, `regime` (cruza abajo EMA200) o `trailing_only` |
| `strategy_params.regime_filter` | `false` | Si es `true`, solo entra en régimen `bull` |
| `strategy_params.vol_window` / `vol_high` | `200` / `0.8` | Ventana y percentil para clasificar el régimen de volatilidad |
| `risk.risk_per_trade` | `0.01` | % del equity arriesgado por trade |
| `risk.max_position_pct` | `0.30` | Tope duro de tamaño por posición |
| `risk.max_open_trades` | `2` | Posiciones simultáneas |
| `risk.daily_loss_limit` | `0.05` | Corta todo el día si el equity cae 5% (por día UTC) |
| `risk.amount_reserve_pct` | `0.05` | Reserva que garantiza lugar para el stop |
| `risk.min_notional_usdt` | `10.0` | Mínimo operable del exchange |
| `fees.taker` / `fees.slippage_bps` | `0.001` / `5` | Costos aplicados en simulación y métricas |
| `fees.bnb_discount` | `false` | Aplica la comisión pagada con BNB (−25% spot / −10% futuros) |
| `dry_run_wallet` | `1000.0` | Cartera inicial simulada |
| `poll_seconds` | `30` | Frecuencia del loop |
| `api_key` / `api_secret` | `""` | Si están vacíos, se leen de `BINANCE_API_KEY` / `BINANCE_API_SECRET` |

---

## Cómo funciona

```
indicators.py   Indicadores puros sobre pandas, todos hacia atrás (rolling/ewm).
strategy.py     Interfaz Strategy + TrendATR. Solo transforma velas en señales;
                NUNCA toca el exchange.
regime.py       Clasificador de régimen (bull / bear / range / volatility) desde ATR, ADX y EMA.
strategy_range.py  RangeRSI: compra sobreventa bajo la banda inferior de Bollinger, solo en rango.
position.py     Trade + PositionManager: stop ATR, trailing, ROI, prioridad de salida,
                tamaño por riesgo.
exchange.py     Envoltura ccxt: velas CERRADAS (descarta la vela en curso), retry con backoff.
brokers.py      PaperBroker (dry-run: slippage + comisión) y LiveBroker (órdenes reales).
engine.py       Bot: estado atómico, circuit breaker diario, ciclo manage -> enter.
backtest.py     Replay sin lookahead, métricas y walk-forward por tramos.
bot.py          CLI delgada: check | backtest | walkforward | trade.
```

### Prioridad de salida (tomada de freqtrade)

Se evalúa en este orden y gana la primera que aplica:

1. **Stop-loss** (incluye trailing; si el stop fue movido por trailing, se reporta
   `trailing_stop_loss`)
2. **ROI** (take-profit por `minimal_roi`)
3. **Señal de salida** de la estrategia

Si entrada y salida coinciden en la misma vela, no se hace nada (evita churn).

### Estrategia `TrendATR`

Entrada long cuando: EMA(20) cruza **arriba** de EMA(50) **y** el precio está sobre EMA(200)
**y** ADX(14) > 20 **y** RSI(14) < 70. Salida: EMA(20) cruza abajo de EMA(50).
El stop es `precio - 2·ATR` (con tope del 5%) y el trailing `high_water - 3·ATR` una vez que
el trade superó +1% de ganancia.

Todos los indicadores son hacia atrás y las señales se calculan solo sobre velas cerradas: no
hay lookahead. El test `test_no_lookahead_signals_are_stable` lo verifica mutando la última
vela y comprobando que las señales previas no cambian.

### Régimen de mercado (`regime.py`)

El mismo bot pierde en rango y gana en tendencia; el régimen pesa más que los indicadores. El
clasificador marca cada vela como `bull`, `bear`, `range` o `volatility` a partir de ADX (¿hay
tendencia?), la posición del precio respecto de EMA(200) (¿hacia dónde?) y el percentil del ATR
(¿la volatilidad es extrema?). En `volatility` lo correcto es reducir exposición, no operar.

### Estrategia `RangeRSI` (mean reversion, solo rango)

La tendencia compra rupturas y en rango se muere de whipsaw; BTC pasa ~40% del tiempo en rango.
`RangeRSI` hace lo contrario: entra long cuando el precio está **bajo la banda inferior** de
Bollinger(20, 2σ) **y** RSI(14) < 30 **y** ADX(14) < 25 **y** el régimen es `range`. Sale al
volver a la banda media o si el RSI pasa 70. Stop y trailing son los mismos (ATR).

```bash
.venv/bin/python bot.py check --strategy RangeRSI --pairs BTC/USDT
```

Tunables: `rsi_buy`, `bb_k`, `adx_max`, `atr_stop_mult` (los períodos 14/20 no se optimizan a
propósito). El default es `rsi_buy=30` (sobreventa de manual), no el 40 que rindió mejor en una
sola ventana: **no se cambia un parámetro por un backtest de una sola ventana**.

### Qué se midió (y la conclusión incómoda)

BTC/ETH 1h. Primero 999 velas (2026-06→09), después **4999 velas** (2026-02-25→09-22).

| Estrategia | 999 velas (BTC/ETH) | 4999 velas (BTC/ETH) | Winrate 4999 |
|---|---|---|---|
| `TrendATR` (default) | −0.15% / −0.55% | −0.41% / **+0.67%** | 40% / 54% |
| `TrendATR exit_mode=regime` | −0.15% / +0.13% | −1.52% / +1.21% | 20% / 54% |
| `RangeRSI rsi30` | −0.00% / −0.16% | −3.38% / −2.77% | 40% / 37% |
| `RangeRSI rsi40` | −0.64% / −0.02% | −6.51% / −5.52% | 44% / 47% |
| *buy & hold* | *+23.5% / +21.2%* | *+21.7% / +33.1%* | — |

Y el desglose que explica todo (4999 velas, BTC/ETH):

| | sin costos | con costos reales | lo que se comió el costo |
|---|---|---|---|
| `TrendATR` | +0.33% / +1.23% | −0.41% / +0.67% | 0.7% / 0.6% |
| `RangeRSI rsi30` | −1.47% / −0.11% | −3.38% / −2.77% | 1.9% / 2.7% |
| `RangeRSI rsi40` | −1.32% / −0.21% | −6.51% / −5.52% | **5.2% / 5.3%** |

Walk-forward (4 tramos, 4999 velas): `RangeRSI rsi30` da −0.75%/−0.72% de media con 1/4 y 1/4
tramos positivos; `rsi40` da −1.59%/−1.30% con 0/4 y 1/4. Consistente, sí, pero consistentemente
perdedor.

**Las tres conclusiones que importan:**

1. **La estrategia de rango no tiene edge.** Sin costos ya pierde plata (−0.1% a −1.5% en 7
   meses): no es que el mercado la mate, es que la señal no predice nada. Con más historia
   empeora, que es lo contrario del overfitting optimista: más datos = más verdad.
2. **La pérdida del `rsi40` es casi puro costo.** 66 trades × ~0.08% del equity = ~5,2%, y el
   resultado real fue −6.5%. En spot VIP 0 (0.10% maker *y* taker) cada operación cuesta lo
   mismo; la única palanca es operar menos. Cualquier estrategia que opere >1 vez por día
   necesita un edge bruto grande para sobrevivir.
3. **Nada de esto le gana a comprar y esperar** (+21.7% / +33.1% en el mismo período). Un bot
   que no vence al buy & hold en la misma ventana no aporta, solo agrega riesgo y comisiones.

Los defaults quedan sin tocar. `--exit-mode regime|trailing_only`, `--regime-filter` y
`--strategy RangeRSI` existen para medir, no porque hayan ganado.

---

## De dónde sale el diseño

Se investigaron los repos de bots de Binance con métricas reales (estrellas, último push,
licencia) y se tomó lo mejor de cada uno. No se importó código: solo ideas.

| Proyecto | Estrellas | Qué se tomó |
|---|---|---|
| [freqtrade](https://github.com/freqtrade/freqtrade) | ~54.6k | Interfaz de estrategia, prioridad de salida, dry-run con slippage, reserva de tamaño, solo velas cerradas |
| [hummingbot](https://github.com/hummingbot/hummingbot) | ~20.1k | — (market making; fuera del alcance de este bot) |
| [jesse](https://github.com/jesse-ai/jesse) | ~8.6k | Separación limpia señal/ejecución: la estrategia no toca el exchange |
| [OctoBot](https://github.com/Drakkar-Software/OctoBot) | ~6.6k | — (no-code; se prefirió código explícito) |
| [passivbot](https://github.com/enarjord/passivbot) | ~2.1k | Stop y trailing escalados por ATR en vez de % fijo |
| [ccxt](https://github.com/ccxt/ccxt) | ~44.1k | Capa de acceso al exchange (usada por freqtrade y hummingbot) |

Se descartaron los repos "con IA" de pocas estrellas (12–209): eran marketing con README
inflado, no código mantenido. Los proyectos grandes y vivos son **todos** basados en reglas,
por una razón: una estrategia determinista se puede medir y reproducir; una que decide por IA
no. `Strategy.can_short` queda como costura para agregar futuros más adelante.

---

## Tests

```bash
.venv/bin/python tests/test_bot.py   # sin pytest
.venv/bin/python -m pytest -q
```

Cubren: warmup y límites de los indicadores, prioridad de salida, que el trailing solo se
mueva a favor, que el tamaño respete riesgo y tope, ausencia de lookahead, etiquetas de régimen
acotadas, determinismo del backtest y del walk-forward, y **el test de un-bar shift**: la señal
de la vela *i* se llena en el `open` de la vela *i+1* (si algún día se rompe, el backtest estaría
operando en el pasado).
