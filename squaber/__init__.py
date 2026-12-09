"""Strategie Squabera (Szczyty i Dna, Strefy Popytu) - osobna odnoga, niezależna od `odbicie/`.

Moduły:
    swingi.py    - struktura trendu OPS/OPD bez look-ahead
    strefy.py    - strefy popytu/podaży z profilu wolumenu + aktywacja
    plynnosc.py  - ATR(14) SMA, „dziwne świece”
    sygnaly.py   - sygnały SD_T1 / SD_T2 / SD_CONT / SP
    wyjscia.py   - silnik wyjść z poziomami SL/TP, BE, trailing ATR / strukturalny
    backtest.py  - pętla po spółkach (równolegle), statystyki, portfel
    wykres.py    - wykres plotly jednej spółki
    settings.json
Opis strategii: docs/SQUABER_STRATEGIE_PIPELINE.md, notatnik: notebooks/squaber.ipynb
"""
