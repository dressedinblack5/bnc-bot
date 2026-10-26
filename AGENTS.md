# bnc-bot — guía para agentes

Bot de trading **spot de Binance, solo cripto**. Autocontenido (pandas + ccxt),
standalone: no importa nada de `../trading-assistant` (ese es forex/oro, análisis
sin ejecución; se comparte convención, no código).

## Reglas duras

1. **Nunca delegar** — el dueño del repo pidió explícitamente que este proyecto se
   trabaje en casa, sin subagentes.
2. **No commitear** sin pedido explícito.
3. Código e identificadores **en inglés**; todo texto visible al usuario **en español**.
4. Python >= 3.12, ruff `line-length 120` (`E,F,I,W`), basedpyright, **<= 250 LOC por archivo**.
5. Usar el venv del proyecto: `.venv/bin/python`, `.venv/bin/pytest`, `.venv/bin/ruff`.
   El `pip` del sistema está bloqueado por PEP 668.
6. Nada nuevo se agrega sin **medirlo contra el backtest** y reportar el número.

## Cómo correr

```bash
.venv/bin/python bot.py check       --pairs BTC/USDT ETH/USDT --timeframe 1h
.venv/bin/python bot.py backtest    --pairs BTC/USDT ETH/USDT --limit 3000
.venv/bin/python bot.py walkforward --pairs BTC/USDT --limit 3000 --folds 4
.venv/bin/python bot.py trade --once          # dry-run
.venv/bin/ruff check . && .venv/bin/python -m pytest -q
```

Flags de experimento: `--exit-mode ema_cross|regime|trailing_only`, `--regime-filter`,
`--strategy TrendATR|RangeRSI` (ej. `backtest --strategy RangeRSI --limit 5000`).

Los datos de mercado siempre se piden a producción (el sandbox de Binance solo sirve ~300 velas);
`testnet` afecta **solo** a las órdenes. `exchange.candles()` pagina de a 1000 velas y descarta
la vela en curso.

## Mapa de módulos

| Archivo | Responsabilidad |
|---|---|
| `indicators.py` | Indicadores puros pandas, todos hacia atrás, warmup NaN |
| `regime.py` | Clasificador de régimen: bull/bear/range/volatility |
| `strategy.py` | `Strategy` + `TrendATR`: convierte velas en señales. Nunca toca el exchange |
| `strategy_range.py` | `RangeRSI`: mean reversion (Bollinger + RSI + ADX bajo) solo en régimen `range` |
| `position.py` | `Trade` + `PositionManager`: stop ATR, trailing, ROI, prioridad de salida, sizing |
| `exchange.py` | Envoltura ccxt: velas **cerradas** (descarta la en curso), retry/backoff |
| `brokers.py` | `PaperBroker` (dry-run, slippage+comisión) y `LiveBroker` |
| `engine.py` | `Bot`: estado atómico, circuit breaker diario, ciclo manage→enter |
| `backtest.py` | `backtest` (replay) + `walkforward` (consistencia por tramos) |
| `config.py` | Carga config, descuento BNB, construcción de la estrategia |
| `bot.py` | CLI delgada: `check | backtest | walkforward | trade` |

Arquitectura clave (forma de freqtrade/jesse): **la estrategia es una función pura**;
el backtest y el motor son los dos adaptadores que le dan velas una por una. Nunca
`if is_backtest` dentro de la estrategia. Si el backtest y el live difieren, el bug
está en el adaptador, no en el mercado.

## Conocimiento verificado (investigación 2026-09)

### Rentabilidad realista

- Retail disciplinado: **1–3 % bruto/mes**, o sea **8–20 % neto anual**. Sostenido >5 %/mes
  en spot es estadísticamente raro; casi siempre hay leverage, una ventana elegida o marketing.
- Mediana de usuarios de plataformas ≈ **12 %/año**; top 10 % 25–35 %; el cuartil peor pierde 5–15 %.
- **~82 % de los backtests que lucen excelentes fallan en vivo.** La causa nº 1 es overfitting;
  la nº 2, costos de transacción omitidos.
- Una subida fuerte de BTC alarga la comparación: si el bot no le gana a **buy & hold** en
  el mismo período, no aporta. El backtest imprime `buy_hold_pct` exactamente para eso.

### Costos reales de Binance (VIP 0, verificado)

| | maker | taker | con BNB |
|---|---|---|---|
| Spot | 0.100 % | 0.100 % | **0.075 %** (−25 %) |
| Futuros USDT-M | 0.020 % | 0.050 % | 0.018 / 0.045 % (−10 %) |

Consecuencia contraintuitiva: **en spot VIP 0 el maker no aporta nada** (maker = taker).
La palanca real es *hacer menos round-trips*, no cambiar el tipo de orden. En futuros el
maker sí es 2,5× más barato, y ahí la orden límite paga. El descuento BNB se activa con
`fees.bnb_discount`; exige tener BNB (que trae su propio riesgo de precio).
El funding de futuros **no** se puede descontar.

### Qué estrategia sobrevive (2026)

| Estrategia | Retorno realista | ¿Alcanza al retail? |
|---|---|---|
| **Funding rate arb** (spot long + perp short, delta-neutral) | 5–15 % anual BTC/ETH; break-even ≈ 28 % anualizado con taker, por eso se entra solo con funding > 0.025–0.03 %/8h | Sí, es la más consistente |
| Trend following con vol-scaling | 25–60 % pero con 20–35 % de drawdown y dependiente del período | Sí (esto es `TrendATR`) |
| Grid / mean reversion | 1–4 %/mes **solo en rango** | Sí |
| Market making | requiere USD 5–50 M+ e infraestructura | No |
| Triangular / cross-exchange | 0–5 % retail, dominado por HFT | No |

Portafolio multi-estrategia vs una sola: −34 % de drawdown y Sharpe 1,8× vs 0,8–1,4.

### Régimen

- BTC pasa ~34–47 % del tiempo en tendencia y ~41–53 % en rango. Estrategias que se adaptan
  al régimen rinden ~47 % más que las estáticas.
- Reglas de detección usadas en `regime.py`: `ADX > 20` → tendencia (bull/bear según la EMA
  de 200); sin tendencia y ATR en percentil >= 0.8 → `volatility` (no operar); si no → `range`.
- **Contexto actual (2026-09-22): BTC ≈ USD 80–86 k atrapado bajo la resistencia de 83–86 k,
  75 % de los indicadores cíclicos bajo su mediana, y la Fed subió 25 pb el 16/09.** Es
  rango/transición: exactamente el régimen donde un cruce EMA 20/50 es whipsaw. El backtest
  perdedor que ya medimos es consistente con eso, no es un bug.

### Medido en este repo (BTC/ETH 1h, 4999 velas, 2026-02-25 → 09-22)

| Estrategia | retorno real | winrate | sin costos | costo |
|---|---|---|---|---|
| `TrendATR` (default) | −0.41 % / +0.67 % | 40 % / 54 % | +0.33 % / +1.23 % | 0.7 % / 0.6 % |
| `RangeRSI rsi30` | −3.38 % / −2.77 % | 40 % / 37 % | −1.47 % / −0.11 % | 1.9 % / 2.7 % |
| `RangeRSI rsi40` | −6.51 % / −5.52 % | 44 % / 47 % | −1.32 % / −0.21 % | 5.2 % / 5.3 % |
| *buy & hold* | *+21.7 % / +33.1 %* | — | — | — |

Tres hechos que no hay que volver a descubrir:

1. **Ninguna estrategia del repo tiene edge.** `RangeRSI` pierde incluso **sin costos**: la señal
   no predice nada. Con más historia empeora (999 → 4999 velas), que es lo contrario del
   overfitting optimista.
2. **`RangeRSI rsi40` es un caso de costo puro:** 66 trades ≈ 5.2 % de equity en comisiones +
   slippage, y el resultado real fue −6.5 %. En spot VIP 0 cada orden cuesta lo mismo (maker =
   taker), así que **la única palanca es operar menos**; >1 trade/día exige un edge bruto grande.
3. **Todo pierde contra buy & hold** en la misma ventana. Un bot que no lo vence no aporta.

El walk-forward (4 tramos) es consistente pero consistentemente negativo (1/4 y 1/4 tramos
positivos). `--regime-filter` fue un no-op en BTC porque las 3 entradas ya caían en `bull`.

### Reglas de validación (no negociables al agregar estrategias)

- Reservar **~30 % de los datos** para out-of-sample y cortar **por fecha**, nunca al azar
  (las series temporales están autocorrelacionadas: un K-fold aleatorio filtra).
- **<= 4 parámetros** (más que eso es entregarle grados de libertad al ruido). Preferir 2–3.
- **>= 30 trades out-of-sample** por tramo para concluir algo.
- Test del **one-bar shift**: decidir en i, llenar en `open[i+1]`. Si el resultado se derrumba,
  el backtest operaba en el pasado. (Un backtest sin edge puede fabricar Sharpe +14,79 solo
  por llenar en la vela de la señal; `backtest.py` ya llena en la vela siguiente.)
- Costos pesimistas: si tu estimación es 0.10 %, modelá 0.15–0.20 %.
- Desconfiar de la métrica "retorno máximo del backtest": es la que más premia el overfitting.
  Mirar en su lugar `walkforward` (desvío entre tramos), Calmar y drawdown.
- Incubación: 30–60 días en testnet/dry-run comparando el log real contra el backtest del
  mismo período antes de escalar. "Un backtest sirve para refutar ideas malas, no para
  validar ideas buenas."

## Pendiente / costuras

- **Futuros (Fase 6)**: `Strategy.can_short` existe y `enter_short` se emite en 0. El objetivo
  que más paga es *funding rate arbitrage*: spot long + perp short del mismo notional, tope
  2–3× (nunca más: es donde liquidan), entrada con funding mediano 24–72 h > 0.025–0.03 %/8h
  (nunca el pico del screener), rebalanceo cuando el delta se desvía > 2 % (por umbral, no por
  tiempo), y corte duro si el funding se invierte. Binance tiene cuentas spot y futuros
  separadas: requiere transferencia manual de margen. Riesgo letal: si llena una pata y la otra
  no, quedás direccional sin querer — límite de 30 s y abortar/deshacer.
- Nunca usar claves con permiso de retiro. Solo trading.
