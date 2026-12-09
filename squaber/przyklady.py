"""Przykłady transakcji krok po kroku: wykres z adnotacjami + opis słowny, dlaczego system kupił i sprzedał.

    from squaber.przyklady import explain_trade, pick_examples, EBOOK_EXAMPLES, find_ebook_trade
    fig, html = explain_trade(trades.loc[123], S)
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
import plotly.graph_objects as go

from squaber.backtest import _arrays, _exit_kwargs, prepare_df, STRATEGY_OF_LEG
from squaber.wyjscia import simulate_exit

_CACHE: dict = {}

LEG_NAMES = {
    "SD_T1": "Szczyty i Dna — odwrócenie trendu spadkowego (moment T1)",
    "SD_T2": "Szczyty i Dna — korekta po wybiciu OPS (moment T2)",
    "SD_CONT": "Szczyty i Dna — kontynuacja trendu wzrostowego",
    "SP": "Strefy Popytu — aktywacja strefy popytu",
}

EXIT_TEXT = {
    "SL": "cena doszła do pierwotnego stop lossa",
    "SL_DEFER": "stop loss wybity na „dziwnej” świecy; decyzję odroczono o sesję, ale spadek trwał dalej, więc pozycja została zamknięta",
    "TREND_BREAK": "zamknięcie pod podciągniętym OPD, czyli załamanie trendu wzrostowego (sprzedaż na otwarciu kolejnej sesji)",
    "TP": "cena doszła do celu (ostatni lokalny szczyt)",
    "BE": "zysk przekroczył ATR(14), stop przeniesiono na cenę wejścia (break-even) i cena do niego wróciła",
    "TRAIL_ATR": "stop podciągany o ATR(14) za ceną został wybity",
    "TRAIL_ATR_DEFER": "trailing stop wybity, decyzja odroczona przez „dziwną” świecę, potem potwierdzona",
    "TIME_EXIT": "minął maksymalny czas trzymania pozycji",
    "OPEN": "pozycja wciąż otwarta (koniec danych)",
}

# Przykłady opisane w ebooku. Dane GPW w all_data zaczynają się 2016-11, więc transakcje z 2016 (JSW, CCC) są poza zakresem.
EBOOK_EXAMPLES = [
    dict(symbol="WLT.WA", date="2017-03-09", leg="SiD",
         note="Kontynuacja trendu: dynamiczna korekta do OPD (tam też strefa popytu). Kupno 13,90 zł, SL pod 13,30 zł "
              "(pod knotem, od którego cena zawróciła). Sprzedaż po załamaniu trendu 20.07.2017 z zyskiem 18,7%."),
    dict(symbol="WLT.WA", date="2017-09-04", leg="SiD",
         note="Odwrócenie trendu: wybicie OPS 12,44 zł, kupno 12,14 zł, SL pod 10,68 zł, częściowa realizacja na 14 zł."),
    dict(symbol="TPE.WA", date="2017-06-15", leg="SiD",
         note="Kontynuacja trendu: kupno 3,26 zł przy OPD 3,10 zł. Połowa sprzedana po wybiciu „małego OPD” 3,89 zł (+19,3%), "
              "reszta po 3,63 zł (+11,3%)."),
    dict(symbol="LPP.WA", date="2018-03-05", leg="SiD",
         note="Ponowne wejście w trend wzrostowy po krótkim załamaniu; ryzyko 2,3% kapitału."),
    dict(symbol="JSW.WA", date="2018-05-15", leg="SP",
         note="Strefy Popytu: po aktywacji strefy kurs w niecałe 24 godziny doszedł do celu."),
]


def get_df(market: str, symbol: str, settings: dict) -> pd.DataFrame:
    key = (market, symbol, json.dumps(settings, sort_keys=True))
    if key not in _CACHE:
        _CACHE[key] = prepare_df(market, symbol, settings)
    return _CACHE[key]


def pick_examples(trades: pd.DataFrame, leg: str) -> dict:
    """Najlepsza, typowa (mediana) i najgorsza zamknięta transakcja danego legu."""
    t = trades[(trades["leg"] == leg) & (trades["exit_reason"] != "OPEN")].sort_values("return_pct")
    if t.empty:
        return {}
    return {"najlepsza": t.iloc[-1], "typowa (mediana)": t.iloc[len(t) // 2], "najgorsza": t.iloc[0]}


def find_ebook_trade(trades: pd.DataFrame, symbol: str, date: str, leg: str, days: int = 30):
    """Transakcja systemu najbliższa dacie z ebooka (±days dni)."""
    d = pd.Timestamp(date)
    t = trades[(trades["symbol"] == symbol)
               & ((trades["strategy"] == "SD") if leg == "SiD" else (trades["leg"] == "SP"))]
    t = t[(t["entry_time"] - d).abs() <= pd.Timedelta(days=days)]
    if t.empty:
        return None
    return t.loc[(t["entry_time"] - d).abs().idxmin()]


def _fmt(x: float) -> str:
    return f"{x:,.2f}".replace(",", " ").replace(".", ",") if np.isfinite(x) else "—"


def _date(ts) -> str:
    return pd.Timestamp(ts).strftime("%Y-%m-%d")


def explain_trade(tr: pd.Series, settings: dict, pad_before: int = 60, pad_after: int = 25,
                  height: int = 620) -> tuple[go.Figure, str]:
    df = get_df(tr["market"], tr["symbol"], settings)
    idx = df.index
    O, H, L, C = (df[k].to_numpy(float) for k in ("Open", "High", "Low", "Close"))
    opd, ops, prev_top, flip = (df[k].to_numpy() for k in ("OPD", "OPS", "PREV_TOP", "FLIP"))
    t = idx.get_loc(tr["signal_time"])
    e = idx.get_loc(tr["entry_time"])
    strat = STRATEGY_OF_LEG[tr["leg"]]
    cfg = settings["szczyty_dna"] if strat == "SD" else settings["strefy_popytu"]
    r = simulate_exit(_arrays(df), e, tr["entry_price"], tr["sl_price"], tr["tp_price"], record=True,
                      **_exit_kwargs(cfg))
    x = r["exit_idx"]
    lo_i, hi_i = max(0, t - pad_before), min(len(df) - 1, x + pad_after)
    v = df.iloc[lo_i:hi_i + 1]

    fig = go.Figure()
    fig.add_candlestick(x=v.index, open=v["Open"], high=v["High"], low=v["Low"], close=v["Close"], name=tr["symbol"],
                        increasing_line_color="#26a69a", decreasing_line_color="#ef5350", showlegend=False)
    fig.add_scatter(x=v.index, y=v["OPD"], name="OPD", mode="lines", line=dict(color="#66bb6a", width=1, shape="hv"))
    fig.add_scatter(x=v.index, y=v["OPS"], name="OPS", mode="lines", line=dict(color="#ef5350", width=1, shape="hv"))

    sp_x = [idx[j] for j, _, _ in r["stop_path"]]
    sp_y = [s for _, s, _ in r["stop_path"]]
    fig.add_scatter(x=sp_x, y=sp_y, name="stop loss (ścieżka)", mode="lines",
                    line=dict(color="#ffa726", width=2.5, shape="hv"))
    if np.isfinite(tr["tp_price"]):
        fig.add_scatter(x=[idx[e], idx[x]], y=[tr["tp_price"]] * 2, name="take profit", mode="lines",
                        line=dict(color="#66bb6a", width=2, dash="dash"))

    def note(xi, y, text, color="#eceff1", ay=-40):
        fig.add_annotation(x=idx[xi], y=y, text=text, showarrow=True, arrowhead=2, arrowcolor=color,
                           font=dict(color=color, size=11), ay=ay, ax=0, bgcolor="rgba(20,20,20,0.7)")

    steps = []
    leg = tr["leg"]
    risk = tr["risk_pct"]

    # ── część zależna od legu: dlaczego jest sygnał ──
    if leg == "SD_T1":
        ops_before = ops[t - 1]
        c_idx = t
        while c_idx > 0 and not np.isclose(L[c_idx], opd[t]) and t - c_idx < 400:
            c_idx -= 1
        j0 = t - 1
        while j0 > 0 and ops[j0 - 1] == ops_before:
            j0 -= 1
        fig.add_scatter(x=[idx[max(j0, lo_i)], idx[t]], y=[ops_before] * 2, mode="lines", name="OPS (wybijany)",
                        line=dict(color="#ef5350", width=3))
        note(c_idx, L[c_idx], f"C = {_fmt(L[c_idx])}", "#66bb6a", ay=40)
        note(t, C[t], "zamknięcie nad OPS", "#42a5f5")
        steps += [
            f"Trwał trend spadkowy, a <b>Ostatni Potwierdzony Szczyt (OPS)</b> wynosił <b>{_fmt(ops_before)}</b>.",
            f"{_date(idx[t])} świeca <b>zamknęła się</b> na {_fmt(C[t])}, czyli powyżej OPS. To odwrócenie trendu "
            f"(sam knot by nie wystarczył).",
            f"Najniższy dołek przed wybiciem, <b>punkt C = {_fmt(opd[t])}</b> ({_date(idx[c_idx])}), staje się "
            f"pierwszym OPD nowego trendu. Stop loss ustawiono tuż pod nim: <b>{_fmt(tr['sl_price'])}</b>.",
        ]
    elif leg == "SD_T2":
        t1 = t
        while t1 > 0 and flip[t1] != 1:
            t1 -= 1
        pk = t1 + int(np.argmax(H[t1:t - 1]))
        lw = pk + 1 + int(np.argmin(L[pk + 1:t + 1]))
        retr = (H[pk] - L[lw]) / (H[pk] - opd[t]) * 100 if H[pk] > opd[t] else np.nan
        note(t1, C[t1], "T1: wybicie OPS", "#42a5f5")
        note(pk, H[pk], f"szczyt po wybiciu {_fmt(H[pk])}", "#eceff1")
        note(lw, L[lw], f"korekta do {_fmt(L[lw])}", "#ffca28", ay=40)
        note(t, C[t], "T2: świeca odwrotu", "#ab47bc")
        steps += [
            f"{_date(idx[t1])} kurs zamknął się nad OPS (odwrócenie trendu, moment T1). Ebook uważa wejście w T1 za "
            f"ryzykowne i woli poczekać na korektę.",
            f"Po wybiciu cena zrobiła szczyt {_fmt(H[pk])} ({_date(idx[pk])}), a potem skorygowała do {_fmt(L[lw])}. "
            f"Korekta zniosła <b>{retr:.0f}%</b> impulsu (wymagane ≥ {settings['szczyty_dna']['t2_min_retrace'] * 100:.0f}%).",
            f"{_date(idx[t])} pojawiła się <b>świeca odwrotu</b> (wzrostowa, zamknięcie {_fmt(C[t])} nad maksimum "
            f"poprzedniej sesji {_fmt(H[t - 1])}), czyli sygnał T2. Stop loss pod OPD / dołkiem korekty: <b>{_fmt(tr['sl_price'])}</b>.",
        ]
    elif leg == "SD_CONT":
        s0 = t
        while s0 > 0 and opd[s0 - 1] == opd[t] and df["TREND"].iat[s0 - 1] == 1:
            s0 -= 1
        a_lvl = prev_top[t]
        fig.add_shape(type="rect", x0=idx[max(s0, lo_i)], x1=idx[t], y0=opd[t], y1=a_lvl, fillcolor="#ffca28",
                      opacity=0.15, line_width=0)
        fig.add_scatter(x=[idx[max(s0, lo_i)], idx[t]], y=[a_lvl] * 2, mode="lines", name="A (poprzedni szczyt)",
                        line=dict(color="#ffca28", width=2, dash="dot"))
        seg_low = L[s0 + 1:t + 1].min()
        lw = s0 + 1 + int(np.argmin(L[s0 + 1:t + 1]))
        note(lw, seg_low, f"korekta do strefy {_fmt(seg_low)}", "#ffca28", ay=40)
        note(t, C[t], "świeca odwrotu", "#26c6da")
        steps += [
            f"Trwał trend wzrostowy. Zamknięcie nad poprzednim szczytem <b>A = {_fmt(a_lvl)}</b> potwierdziło "
            f"<b>OPD = {_fmt(opd[t])}</b> ({_date(idx[s0])}).",
            f"Cena skorygowała do <b>strefy kupna [OPD, A]</b> (żółte pole), z dołkiem {_fmt(seg_low)} "
            f"({_date(idx[lw])}). Trend pozostał nienaruszony, bo nie było zamknięcia pod OPD.",
            f"{_date(idx[t])} pojawiła się <b>świeca odwrotu</b> (zamknięcie {_fmt(C[t])} nad maksimum poprzedniej sesji), "
            f"czyli sygnał kontynuacji. Stop loss pod OPD / dołkiem korekty: <b>{_fmt(tr['sl_price'])}</b>.",
        ]
    elif leg == "SP":
        zlo, zhi = tr["zone_lo"], tr["zone_hi"]
        mid = (zlo + zhi) / 2
        k = t - 1
        while k > 0 and C[k] <= zhi:
            k -= 1
        dip_i = k + 1 + int(np.argmin(L[k + 1:t + 1]))
        x0 = idx[max(k - 10, lo_i)]
        fig.add_shape(type="rect", x0=x0, x1=idx[min(x, len(idx) - 1)], y0=zlo, y1=zhi, fillcolor="#66bb6a",
                      opacity=0.2, line_width=0)
        fig.add_shape(type="line", x0=x0, x1=idx[t], y0=mid, y1=mid, line=dict(color="#66bb6a", width=1, dash="dot"))
        neg = zlo * (1 - settings["strefy_popytu"]["neg_buffer"])
        fig.add_shape(type="line", x0=x0, x1=idx[t], y0=neg, y1=neg, line=dict(color="#ef5350", width=1, dash="dot"))
        note(k, C[k], "kurs nad strefą", "#eceff1")
        note(dip_i, L[dip_i], f"spadek do {_fmt(L[dip_i])}", "#ffca28", ay=40)
        note(t, C[t], "wybicie górą = aktywacja", "#66bb6a")
        steps += [
            f"Profil wolumenu z ostatnich {settings['strefy_popytu']['vp_window']} sesji wskazał <b>strefę "
            f"[{_fmt(zlo)} – {_fmt(zhi)}]</b> (środek {_fmt(mid)}), czyli poziomy, na których historycznie przeszło najwięcej obrotu.",
            f"{_date(idx[k])} kurs był <b>nad strefą</b> (zamknięcie {_fmt(C[k])}).",
            f"Potem spadł do {_fmt(L[dip_i])} ({_date(idx[dip_i])}): <b>poniżej środka</b> strefy, ale <b>nie niżej niż "
            f"1% pod jej dołem</b> ({_fmt(neg)}).",
            f"{_date(idx[t])} zamknął się z powrotem <b>nad strefą</b> ({_fmt(C[t])}), co oznacza aktywację strefy. "
            f"W promieniu 5% nad strefą nie było aktywnej strefy podaży.",
            f"Stop loss = dół strefy − 1% = <b>{_fmt(tr['sl_price'])}</b>. Take profit = ostatni lokalny szczyt "
            f"<b>{_fmt(tr['tp_price'])}</b>. RR = <b>{tr['rr_signal']:.2f}</b> (wymagane > {settings['strefy_popytu']['rr_min']}).",
        ]

    # ── wejście, prowadzenie, wyjście ──
    note(e, tr["entry_price"], f"KUPNO {_fmt(tr['entry_price'])}", "#42a5f5", ay=-60)
    col = "#66bb6a" if tr["return_pct"] > 0 else "#ef5350"
    note(x, r["exit_price"], f"SPRZEDAŻ {_fmt(r['exit_price'])} ({tr['return_pct']:+.1f}%)", col, ay=-60)
    fig.add_vline(x=idx[t], line_dash="dot", line_color="#90a4ae", line_width=1)

    moves = sum(1 for a, b in zip(sp_y, sp_y[1:]) if b > a)
    kinds = []
    for _, _, kd in r["stop_path"]:
        if not kinds or kinds[-1] != kd:
            kinds.append(kd)
    kind_txt = {"SL": "pierwotny", "BE": "break-even", "TRAIL_ATR": "trailing ATR(14)", "TREND_BREAK": "pod kolejnymi OPD"}
    steps.append(f"Kupno na <b>otwarciu następnej sesji</b> ({_date(idx[e])}) po <b>{_fmt(tr['entry_price'])}</b>. "
                 f"Ryzyko do stop lossa: <b>{risk:.1f}%</b>.")
    if moves:
        steps.append(f"W trakcie pozycji stop został podniesiony <b>{moves}×</b> (pomarańczowa linia; tryby: "
                     f"{' → '.join(kind_txt.get(k, k) for k in kinds)}).")
    else:
        steps.append("Stop nie był przesuwany.")
    steps.append(f"{_date(idx[x])}: <b>{EXIT_TEXT.get(r['exit_reason'], r['exit_reason'])}</b>. Wyjście po "
                 f"{_fmt(r['exit_price'])}, wynik <b style='color:{col}'>{tr['return_pct']:+.2f}%</b> "
                 f"({tr['return_pct'] / risk:+.2f} R) po {r['hold_bars']} sesjach.")

    fig.update_layout(height=height, template="plotly_dark", xaxis_rangeslider_visible=False,
                      title=f"{tr['symbol']} · {LEG_NAMES[leg]} · {_date(idx[t])}",
                      margin=dict(l=50, r=30, t=50, b=30), legend=dict(orientation="h", y=1.02))
    html = (f"<div style='font-family:sans-serif;font-size:13px;line-height:1.55;max-width:1000px;margin:4px 0 18px'>"
            f"<ol style='margin:0;padding-left:20px'>{''.join(f'<li>{s}</li>' for s in steps)}</ol></div>")
    return fig, html
