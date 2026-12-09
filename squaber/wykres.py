"""Wykres jednej spółki: świece + OPS/OPD + strefy popytu + sygnały i transakcje."""
from __future__ import annotations

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from squaber.backtest import compute_signals, prepare_df

LEG_COLORS = {"SD_T1": "#42a5f5", "SD_T2": "#ab47bc", "SD_CONT": "#26c6da", "SP": "#66bb6a"}


def plot_symbol(market: str, symbol: str, settings: dict, trades: pd.DataFrame | None = None,
                start: str | None = None, end: str | None = None, height: int = 750) -> go.Figure:
    df = prepare_df(market, symbol, settings)
    if df is None:
        raise ValueError(f"Brak danych: {market}/{symbol}")
    sigs, extras = compute_signals(df, settings, 0)
    lo_ts = pd.Timestamp(start) if start else df.index[max(0, len(df) - 500)]
    hi_ts = pd.Timestamp(end) if end else df.index[-1]
    view = df.loc[lo_ts:hi_ts]

    fig = make_subplots(rows=2, cols=1, shared_xaxes=True, row_heights=[0.8, 0.2], vertical_spacing=0.03)
    fig.add_candlestick(x=view.index, open=view["Open"], high=view["High"], low=view["Low"], close=view["Close"],
                        name=symbol, increasing_line_color="#26a69a", decreasing_line_color="#ef5350",
                        row=1, col=1)
    fig.add_scatter(x=view.index, y=view["OPD"], name="OPD", mode="lines",
                    line=dict(color="#66bb6a", width=1.5, shape="hv"), row=1, col=1)
    fig.add_scatter(x=view.index, y=view["OPS"], name="OPS", mode="lines",
                    line=dict(color="#ef5350", width=1.5, shape="hv"), row=1, col=1)
    fig.add_scatter(x=view.index, y=view["PREV_TOP"], name="A (strefa kontynuacji)", mode="lines",
                    line=dict(color="#ffca28", width=1, dash="dot", shape="hv"), row=1, col=1)

    # strefy popytu z ostatniego przeliczenia profilu (szare) - tylko gdy widok kończy się na końcu danych
    if hi_ts >= df.index[-1]:
        for z in extras["zones"]:
            fig.add_hrect(y0=z.lo, y1=z.hi, fillcolor="#9e9e9e", opacity=0.12, line_width=0, row=1, col=1)

    idx = df.index
    for leg, color in LEG_COLORS.items():
        pts = [s for s in sigs if s["leg"] == leg and lo_ts <= idx[s["idx"]] <= hi_ts]
        if not pts:
            continue
        fig.add_scatter(x=[idx[s["idx"]] for s in pts], y=[df["Low"].iat[s["idx"]] * 0.985 for s in pts],
                        mode="markers", name=leg, marker=dict(symbol="triangle-up", size=11, color=color),
                        hovertext=[f"{leg} SL={s['sl']:.2f} TP={s['tp']:.2f}" for s in pts], row=1, col=1)
        if leg == "SP":   # aktywowana strefa - zielony prostokąt na 10 sesji
            for s in pts:
                x1 = idx[min(s["idx"] + 10, len(idx) - 1)]
                fig.add_shape(type="rect", x0=idx[s["idx"]], x1=x1, y0=s["zone_lo"], y1=s["zone_hi"],
                              fillcolor="#66bb6a", opacity=0.25, line_width=0, row=1, col=1)

    if trades is not None and not trades.empty:
        tr = trades[(trades["symbol"] == symbol) & (trades["entry_time"] >= lo_ts) & (trades["entry_time"] <= hi_ts)]
        for _, r in tr.iterrows():
            col = "#66bb6a" if r["return_pct"] > 0 else "#ef5350"
            fig.add_scatter(x=[r["entry_time"], r["exit_time"]], y=[r["entry_price"], r["exit_price"]],
                            mode="lines+markers", line=dict(color=col, width=2, dash="dash"),
                            marker=dict(size=7), showlegend=False,
                            hovertext=f"{r['leg']} {r['exit_reason']} {r['return_pct']:+.1f}%", row=1, col=1)
            fig.add_shape(type="line", x0=r["entry_time"], x1=r["exit_time"], y0=r["sl_price"], y1=r["sl_price"],
                          line=dict(color="#ef5350", width=1, dash="dot"), row=1, col=1)
            if np.isfinite(r["tp_price"]):
                fig.add_shape(type="line", x0=r["entry_time"], x1=r["exit_time"], y0=r["tp_price"],
                              y1=r["tp_price"], line=dict(color="#66bb6a", width=1, dash="dot"), row=1, col=1)

    fig.add_bar(x=view.index, y=view["Volume"], name="Wolumen", marker_color="#546e7a", row=2, col=1)
    w = view[view["WEIRD_CANDLE"] == 1]
    if len(w):
        fig.add_scatter(x=w.index, y=w["High"] * 1.01, mode="markers", name="dziwna świeca",
                        marker=dict(symbol="x", size=7, color="#ffa726"), row=1, col=1)
    fig.update_layout(height=height, template="plotly_dark", xaxis_rangeslider_visible=False,
                      title=f"{symbol} ({market})", margin=dict(l=50, r=30, t=50, b=30),
                      legend=dict(orientation="h", y=1.02))
    return fig
