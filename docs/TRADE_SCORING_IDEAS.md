# Trade Scoring — Ideas

Brainstorm for automatically rating whether a found signal (from `mackowe_sygnaly.py`)
is worth entering, instead of taking every signal that passes the current
volume/CMO gates. Nothing here is implemented yet — this is a running list to
revisit and prune.

## 1. Rule-based composite score (quick win)

Combine indicators already computed in `add_indicators()` — `CMO`, `vol_ratio`,
`RSI`, `ATR_PCT`, `BB_PCT`, `AROON`, `EMA20_SLOPE_N` — into a weighted score per
signal (deeper CMO oversold + bigger volume spike + tighter BB squeeze = higher
score). Threshold or rank by it.

- Fast to build, easy to reason about.
- Weights are guessed, not learned — likely to be a rough first cut.

## 2. Expectancy-by-bucket

The `signal_game2.ipynb` backtest cell already groups trade outcomes by
`pattern` and shows win rate / avg return. Extend the grouping to include
context bins, e.g. `pattern × ATR_PCT quantile × vol_ratio quantile × market
regime`, and only take signals whose historical bucket had positive
expectancy.

- Just a lookup table, no model — very interpretable.
- Needs enough samples per bucket or it's noise; watch for overfitting to a
  handful of trades in any one bucket.
- Reuses `res_raw` / `cases_df` already produced in the notebook — cheapest
  next step to prototype.

## 3. ML classifier / meta-labeling (López de Prado style)

`mackowe_sygnaly` decides *whether* to signal. Train a secondary model
(logistic regression, gradient boosting) that predicts *whether to take* a
given signal, using the same context features as inputs and the TBM outcome
(WIN / LOSS / TIME) as the label. This is "meta-labeling" — the primary
strategy stays a filter, the model adds a probability-of-success on top,
which can also feed position sizing.

- Needs careful walk-forward / time-based splits (no leakage across time or
  symbols — many signals per symbol are correlated).
- See "What I think about ML" below for more detail.

## 4. Regime / market filter

Score partly on broader context — overall market trend (e.g. SPY/BTC above or
below its 200 EMA), sector/asset volatility regime, day-of-week or
seasonality — since mean-reversion setups likely behave very differently in
trending vs. choppy markets.

## 5. Human-in-the-loop bootstrapping via `signal_game2.ipynb`

The buy/skip game already collects human judgment on signals. Those
recorded decisions could double as labeled training data for idea #3, or at
minimum reveal which features experienced eyes actually weight when they
choose "skip."

## 6. Ensemble / ranking instead of binary accept-reject

Rather than a hard filter, rank all signals each day/week by score and only
take the top N. Handles "too many candidates, limited capital" better than a
fixed threshold, and degrades more gracefully than a cliff-edge cutoff.

---

## What I think about ML (idea #3)

Worth trying, but only after #2 (expectancy-by-bucket) has been checked —
that's the cheap way to find out if there's real signal in these features at
all before spending effort on a model. If the buckets show no consistent
edge, an ML model will likely just fit noise more convincingly.

Given the current dataset it should be treated as a *meta-label*, not a
primary strategy: the pattern/volume/CMO signal generator keeps deciding
*when a signal exists*; the model only answers *should this particular one
be taken*, using context features that already exist (`ATR_PCT`, `vol_ratio`,
`RSI`, `BB_PCT`, `AROON`, `CMO`) as inputs and the TBM `exit_reason` as the
label. That's a much easier learning problem than trying to predict returns
directly, and keeps the human-understandable trading logic in charge.

Concrete risks to design around, specific to this repo's data:
- **Leakage across time and symbols.** Signals cluster in time (a market-wide
  drop triggers many symbols' hammers in the same week) and TBM windows
  overlap. A plain random train/test split will leak future info. Needs
  time-based (walk-forward) splits, and probably grouping by week/regime
  rather than by individual trade.
- **Sample size.** `all_data/` covers sp500 + crypto + europe + poland, but
  after filtering to signals that pass the vol/CMO gates, actual trade counts
  per symbol are still fairly small — a gradient-boosted tree with many
  features can overfit fast. Start with a simple, regularized model
  (logistic regression) as a baseline before anything fancier.
- **Non-stationarity.** Market regimes change; a model trained on 2018-2022
  data may not generalize to now. Walk-forward validation (train on a
  rolling window, test on the next slice) matters more than a single
  train/test split.
- **Feature leakage from the label itself.** Make sure nothing derived from
  post-entry price action (e.g. `entry_atr` computed after entry, or any
  column touched by `moving_triple_barrier_labels`) sneaks into the training
  features — only pre-entry, signal-time information should be used.

Net take: promising, but do #2 first as a cheap diagnostic, and treat #3 as
meta-labeling on top of the existing rule-based signal generator rather than
a replacement for it.

## Next ideas

_(placeholder — append new brainstormed ideas here as they come up)_
