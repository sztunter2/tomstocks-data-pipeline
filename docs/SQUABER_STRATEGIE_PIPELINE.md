# Strategie Squabera → pipeline danych TomStocks

Źródło: `materialy/Strategie-Inwestycyjne-w-Squaber.com-ebook-v1.7.pdf` (Baron, Tuszkiewicz, 2024).
Ebook opisuje dwie strategie long-only: **Szczyty i Dna** (struktura trendu Dowa, długi termin)
i **Strefy Popytu** (profil wolumenu, krótki termin). Ten dokument opisuje, jak przełożyć je na
reguły mechaniczne i wpiąć w istniejący pipeline (sygnały → wejście → wyjście → `main_strat.ipynb`).

> **Status (2026-11-02):** zaimplementowane jako osobna odnoga `squaber/` (niezależna od `odbicie/`,
> współdzieli tylko loader CSV `core.ladowanie_danych.load_symbol_data_safe`) + notatnik
> `notebooks/squaber.ipynb`. Parametry w `squaber/settings.json`. Sekcje 2–3 poniżej opisują
> pierwotny wariant „wpięcia w main_strat” – obecna implementacja realizuje te same reguły w osobnym pakiecie.

---

## 1. Streszczenie strategii (to, co da się zmechanizować)

### 1.1 Szczyty i Dna (SiD)

| Parametr (wg ebooka) | Wartość |
|---|---|
| Kierunek | tylko long |
| Interwał decyzyjny | **dzienny** (wybicia liczone ceną zamknięcia) |
| Średni czas pozycji | ~116 dni kalendarzowych |
| Średni SL / TP | −10,15% / +20,61% (TP = pierwszy cel, potem prowadzenie trendem) |
| Średni RR | ~2,03 |
| Ryzyko na transakcję | ≤ 4% portfela (średnio ~1%), 5–7 pozycji |

**Pojęcia:**
- **OPS – Ostatni Potwierdzony Szczyt** (trend spadkowy): lokalne maksimum B między minimami A i C, gdzie **C < A**.
- **OPD – Ostatnie Potwierdzone Dno** (trend wzrostowy): lokalne minimum B między maksimami A i C, gdzie **C > A**.

**Reguły doprecyzowujące (str. 21–23):**
1. Korekta jest „ważna”, gdy trwa **≥ 3 świece** (licząc od świecy robiącej nowe ekstremum) **lub** znosi **≥ 30% poprzedniego impulsu** (impuls mierzony od ekstremów – knotów).
2. Przesunięcie OPS/OPD wymaga **zamknięcia** świecy dziennej powyżej lokalnego szczytu / poniżej lokalnego dołka. Sam knot nie wystarcza.
3. Wybicie OPS/OPD (zanegowanie trendu) – również wyłącznie **zamknięciem**.

**Sygnały kupna:**
- **Odwrócenie trendu spadkowego** – T1: zamknięcie powyżej OPS (bardziej ryzykowne); T2: korekta po wybiciu OPS (preferowane). Gdy korekty nie ma → brak transakcji. **SL: pod punktem C** (ostatni dołek przed wybiciem).
- **Kontynuacja trendu wzrostowego** – kupno na korekcie do strefy między OPD (B) a poprzednim szczytem (A). SL pod OPD (lub pod knotem, od którego cena realnie zawróciła – przykład WLT).

**Wyjście:** przesuwanie SL za kolejnymi OPD; wyjście po zamknięciu poniżej OPD (załamanie trendu).
Opcjonalnie realizacja części pozycji na pierwszym celu (+~20%), gdy SL nie da się podciągnąć.

**Filtry:** trend niejednoznaczny (boczny) → pomiń. Sygnały: amplituda ostatnich swingów wyraźnie
mniejsza od poprzednich (ABC vs DEF…) albo gwałtownie rosnąca amplituda. Do tego „dziwne świece”
(pkt 1.3) i – w oryginale – ocena fundamentalna wpływająca na wielkość pozycji (nie mamy danych → pomijamy).

### 1.2 Strefy Popytu (SP)

| Parametr | Wartość |
|---|---|
| Kierunek | tylko long |
| Interwał | dzienny (oryginalnie intraday-tick do budowy profilu) |
| Średni czas pozycji | ~8 dni |
| Średni SL / TP | −2,8% / +7,33%, RR ~2,62 |
| Prowizja w wynikach | 0,25% / transakcję |
| Wielkość pozycji | stała kwota na pozycję (śr. 5, maks. 11 jednocześnie) |

**Wyznaczanie stref:** wygładzony histogram (wolumen + liczba transakcji) po poziomach cen →
skupiska = potencjalne strefy (szare). Algorytm Squabera jest zamknięty – odtwarzamy go przybliżeniem
(Volume Profile, pkt 3.2).

**Aktywacja strefy popytu (zielona):**
1. kurs jest **nad** nieaktywną strefą,
2. cena spada **co najmniej poniżej środka** strefy,
3. ale **nie niżej niż ~1% pod dolną krawędzią**,
4. następnie wybija się **górą** ze strefy → aktywacja = sygnał.

(Strefa podaży – lustrzanie.) Powrót strefy do koloru szarego = anulowanie sygnału (jeśli jeszcze nie weszliśmy).

**Warunki wejścia:**
1. spółka z zamkniętego, płynnego uniwersum,
2. brak innej **aktywnej strefy (podaży)** w promieniu ~5% nad górną krawędzią strefy,
3. **RR > 1,5** (podniesienie do 2,0 ≈ −25% transakcji).

**Poziomy:** SL = poziom negacji strefy (dolna krawędź − ~1%); TP = **ostatnie lokalne maksimum** na
wykresie. Brak TP lub TP tuż nad strefą → pomiń.

**Prowadzenie pozycji:**
- gdy zysk > **ATR(14)** → SL na **break-even**, potem trailing **ATR(14)** sesja po sesji,
- gdy TP > 10% od wejścia – dopuszczalna ręczna ochrona zysków (u nas = to samo ATR-trailing),
- TP realizowany zawsze na wyznaczonym poziomie.

### 1.3 „Dziwne świece” (wspólne)

Wskaźnik płynności: `illiq_t = ((High_t − Low_t) / Close_{t−1}) / Volume_t`, standaryzowany na tle
średniej z N sesji. Wysoka wartość = mało akcji przesunęło kurs o 1 p.p. Reguła: jeśli **decyzja o
stracie** (wybicie SL / OPD) wypada na „dziwnej” świecy → odrocz do następnej sesji; wykonaj tylko
gdy ruch jest kontynuowany. Realizacja zysku – nigdy nie odraczana.

---

## 2. Gdzie to wpiąć w obecny pipeline

Obecny przepływ:

```
core/ladowanie_danych.create_stock_dfs  →  dfs_1d / dfs_1w (+ add_indicators)
core/dodanie_formacji.add_candle_patterns
odbicie/mackowe_sygnaly.py   → signals_df (symbol, signal_time, entry_time, pattern, signal_close)
odbicie/odbicie_atr.py       → entries_df (entry_time, entry_price, entry_atr, …)
odbicie/tbm.py               → trades (exit_time, exit_price, return_pct, exit_reason, hold_bars)
notebooks/main_strat.ipynb   → LEGS = {nazwa: {signal: <kolumna>, exit: {kind: …}}}
```

Kluczowa różnica: obecne wyjścia (`moving_triple_barrier_labels`, `first_profitable_close_labels`)
są **względne (mnożniki ATR)**. Squaber ma **bezwzględne poziomy z struktury rynku** (SL pod dołkiem C,
TP na lokalnym maksimum, trailing za OPD). Potrzebny jest więc nowy moduł wyjść z poziomami cenowymi
przenoszonymi z sygnału.

### Proponowane nowe pliki

| Plik | Zawartość |
|---|---|
| `core/swingi.py` | detekcja swingów + maszyna stanów trendu (OPS/OPD), wspólna dla SiD i TP w SP |
| `core/strefy.py` | rolling Volume Profile → strefy, maszyna stanów aktywacji popyt/podaż |
| `core/plynnosc.py` | wskaźnik „dziwnych świec” (`ILLIQ_Z`, `WEIRD_CANDLE`) |
| `odbicie/szczyty_dna.py` | `add_szczyty_dna(df, settings)` → kolumny sygnałów i poziomów |
| `odbicie/strefy_popytu.py` | `add_strefy_popytu(df, settings)` → kolumny sygnałów i poziomów |
| `odbicie/level_exits.py` | `level_exit_labels(...)` – wyjście po poziomach SL/TP + BE/trailing ATR + trailing strukturalny |

Moduły **dopisują kolumny do df** (tak jak `add_indicators` / `add_candle_patterns`), dzięki czemu
`main_strat.ipynb` wybiera je przez `LEGS[...]['signal']` bez przebudowy pętli.

### Kontrakt kolumn (dopisywane do dziennego df)

| Kolumna | Znaczenie |
|---|---|
| `TREND_STATE` | `1` wzrostowy, `-1` spadkowy, `0` niejednoznaczny |
| `OPS`, `OPD` | aktualny poziom OPS / OPD (forward-fill, NaN gdy brak) – znany na zamknięciu danej świecy |
| `SD_REVERSAL_T1` | 1 na świecy, która zamknęła się nad OPS |
| `SD_REVERSAL_T2` | 1 na świecy wejścia po korekcie po wybiciu OPS |
| `SD_CONTINUATION` | 1 na korekcie do strefy [OPD, poprzedni szczyt] w trendzie wzrostowym |
| `SD_SL` | SL dla sygnału z tej świecy (dołek C / OPD / knot odbicia) |
| `SD_TP1` | pierwszy cel (np. poprzedni szczyt lub projekcja impulsu) – opcjonalny |
| `SP_ZONE_LO`, `SP_ZONE_HI` | granice aktywowanej strefy popytu |
| `SP_SIGNAL` | 1 na świecy aktywacji strefy popytu, która przeszła filtry (podaż w 5%, RR) |
| `SP_SL`, `SP_TP`, `SP_RR` | poziomy i RR dla sygnału |
| `ILLIQ_Z`, `WEIRD_CANDLE` | płynność / flaga „dziwnej świecy” |

---

## 3. Implementacja krok po kroku

### 3.1 `core/swingi.py` – OPS/OPD bez look-ahead

Pivoty typu `argrelextrema` / „N świec z każdej strony” **patrzą w przyszłość** – nie wolno ich użyć
w backteście. Zamiast tego maszyna stanów przetwarzana świeca po świecy (wszystko znane na Close_t):

```
stan: kierunek bieżącego ruchu (up/down), ekstremum ruchu (cena, indeks),
      początek impulsu, liczba świec korekty, lista potwierdzonych swingów

dla każdej świecy t:
  if ruch == up:
      if High_t > ext_high:  ext_high = High_t; korekta_bars = 0      # nowe ekstremum
      else:                  korekta_bars += 1
      korekta_ok = korekta_bars >= 3 (licząc świecę z ekstremum jako 1.)
                   or (ext_high - min(Low od ext)) >= 0.30 * (ext_high - impuls_start_low)
      if korekta_ok: szczyt kandydujący = ext_high
      # potwierdzenie dołka korekty jako nowego OPD: Close_t > szczyt kandydujący
      # zanegowanie trendu: Close_t < OPD → TREND_STATE = -1, OPS = ostatni szczyt
  analogicznie dla ruchu down (OPS)
```

Wynik: seria swingów `(idx, cena, typ H/L)` + kolumny `OPS`, `OPD`, `TREND_STATE`, `LAST_LOW_C`.
Parametry w `config/settings.json`: `corr_min_bars=3`, `corr_min_retrace=0.30`, `break_on_close=true`.

**Trend niejednoznaczny** (`TREND_STATE=0`): stosunek amplitudy ostatniego swingu do mediany z
ostatnich k swingów `< amp_min_ratio` (np. 0,5) lub `> amp_max_ratio` (np. 2,0) – oba progi do
kalibracji (ebook nie podaje liczb).

### 3.2 `core/strefy.py` – przybliżenie stref Squabera

Nie mamy ticków ani liczby transakcji, tylko OHLCV dzienne. Przybliżenie:

1. Okno kroczące `vp_window` (np. 250 sesji) **kończące się na t−1**.
2. Wolumen każdej świecy rozkładamy na siatkę cen `[Low, High]` (równomiernie lub trójkątnie z
   wierzchołkiem w `(H+L+C)/3`). Siatka logarytmiczna, np. `vp_bins = 100`.
3. Wygładzenie (Gauss, `vp_smooth_sigma`), wykrycie lokalnych maksimów (`scipy.signal.find_peaks`
   z `prominence`) → strefa = przedział wokół piku, gdzie histogram > `vp_zone_frac × wysokość piku`.
4. Przeliczanie profilu co `vp_recalc_every` sesji (np. 5) – wystarczy i jest ~5× szybsze.
   Strefy „żyją” – mogą znikać; sygnał już otwartej pozycji pozostaje ważny (zgodnie z ebookiem).

Maszyna stanów dla każdej strefy (popyt):

```
IDLE      → ARMED     gdy Close > zone_hi (kurs nad strefą)
ARMED     → DIPPED    gdy Low <= zone_mid
DIPPED    → INVALID   gdy Low <  zone_lo * (1 - 0.01)          # za głęboko
DIPPED    → ACTIVE    gdy Close > zone_hi                       # wybicie górą = sygnał
ACTIVE    → anulowana gdy strefa zniknie przed wejściem
```

Pytanie do kalibracji: czy „spadek poniżej środka” liczyć Low czy Close – ebook mówi „cena”,
zacznijmy od Low, porównać oba warianty.

Strefy podaży – lustrzana maszyna; potrzebne tylko do filtra „brak aktywnej podaży w 5% nad `zone_hi`”.

### 3.3 `odbicie/strefy_popytu.py` – poziomy i filtry

```
SP_SL = zone_lo * (1 - 0.01)
SP_TP = ostatnie potwierdzone swing-high (z core/swingi.py) powyżej zone_hi
        → brak TP lub (SP_TP - entry) < min_tp_pct → odrzuć
SP_RR = (SP_TP - entry) / (entry - SP_SL)            # entry = Close świecy aktywacji (lub Open t+1)
filtr: SP_RR > rr_min (1.5); brak aktywnej strefy podaży w [zone_hi, zone_hi*1.05]
opcjonalnie: uniwersum = top-N płynnych spółek (obrót / ILLIQ_Z), tylko TREND_STATE == 1
```

### 3.4 `odbicie/szczyty_dna.py`

- `SD_REVERSAL_T1`: `TREND_STATE` zmienia się z −1 na 1 przez `Close > OPS`. `SD_SL = LAST_LOW_C`.
- `SD_REVERSAL_T2`: po T1 czekamy max `t2_max_wait` sesji na korektę (≥ `t2_min_retrace` impulsu
  wybicia, np. 30–50%) i świecę odwrotu (Close > High poprzedniej lub prosta formacja z
  `add_candle_patterns`). Brak korekty w oknie → brak sygnału. SL bez zmian (pod C).
- `SD_CONTINUATION`: `TREND_STATE == 1`, cena wchodzi do `[OPD, prev_swing_high]`; wejście na
  pierwszej świecy odwrotu w tej strefie. `SD_SL = min(OPD, Low świecy odwrotu) * (1 - sl_buffer)`.
- Filtr ryzyka: odrzuć sygnały z `(entry - SD_SL)/entry > max_sl_pct` (np. 15%) – pozycja i tak
  byłaby mikroskopijna przy limicie 4% portfela.

### 3.5 `odbicie/level_exits.py` – wspólny silnik wyjść

Sygnatura spójna z `tbm.py` (ten sam wynik: `exit_time, exit_price, return_pct, exit_reason, hold_bars`):

```python
def level_exit_labels(
    entries_df,                 # wymaga: symbol, entry_time, entry_price, sl_price; opcjonalnie tp_price
    market_data_daily,
    max_holding_bars=None,      # SP: np. 30; SiD: None (trzymaj do załamania trendu)
    be_after_atr=None,          # SP: 1.0 → BE gdy zysk > 1×ATR14
    trail_atr=None,             # SP: 1.0 → SL = max(SL, High_max - 1×ATR14) sesja po sesji
    trail_structural=False,     # SiD: SL = max(SL, OPD z df) ; wyjście na zamknięciu < OPD
    sl_on_close=False,          # SiD: True (decyzja zamknięciem); SP: False (zlecenie SL intraday)
    defer_weird=False,          # odrocz SL o 1 sesję, jeśli świeca WEIRD_CANDLE
    partial_tp1=None,           # SiD: ułamek pozycji realizowany na SD_TP1 (np. 0.5)
    atr_col='ATR14',
)
```

Kolejność w świecy (konserwatywnie): luka na Open poza SL/TP → fill po Open; potem SL przed TP gdy
oba w zasięgu jednej świecy; aktualizacja BE/trailingu **po** sprawdzeniu barier (żeby nie użyć
High bieżącej świecy do podciągnięcia SL, który ta sama świeca wybija). Brak wyjścia do końca danych →
`OPEN`, jak w obecnym notebooku.

`exit_reason`: `SL`, `TP`, `BE`, `TRAIL_ATR`, `TREND_BREAK`, `TP1_PARTIAL`, `TIME_EXIT`, `OPEN`.

Uwaga: ATR w `add_indicators` ma okres z ustawień (`atr_len`), a `odbicie_atr.compute_long_atr`
używa 20. Squaber wymaga ATR(14) SMA – dodać osobną kolumnę `ATR14` (prosta średnia TR, jak
w `compute_long_atr`, nie RMA z pandas_ta).

### 3.6 Konfiguracja – `config/settings.json`

```json
"szczyty_dna": {
    "corr_min_bars": 3,
    "corr_min_retrace": 0.30,
    "break_on_close": true,
    "amp_min_ratio": 0.5,
    "amp_max_ratio": 2.0,
    "t2_max_wait": 20,
    "t2_min_retrace": 0.3,
    "sl_buffer": 0.005,
    "max_sl_pct": 0.15
},
"strefy_popytu": {
    "vp_window": 250,
    "vp_bins": 100,
    "vp_smooth_sigma": 2,
    "vp_zone_frac": 0.6,
    "vp_recalc_every": 5,
    "neg_buffer": 0.01,
    "supply_clear_pct": 0.05,
    "rr_min": 1.5,
    "min_tp_pct": 0.02,
    "be_after_atr": 1.0,
    "trail_atr": 1.0,
    "atr_len": 14,
    "max_holding_bars": 30
},
"liquidity": { "illiq_window": 60, "weird_z": 3.0 }
```

### 3.7 `notebooks/main_strat.ipynb`

1. W komórce Config dodać legi:

```python
LEGS = {
    ...,
    'SiD T1':       dict(signal='SD_REVERSAL_T1',  exit=dict(kind='levels', sl_col='SD_SL', trail_structural=True, sl_on_close=True)),
    'SiD T2':       dict(signal='SD_REVERSAL_T2',  exit=dict(kind='levels', sl_col='SD_SL', trail_structural=True, sl_on_close=True)),
    'SiD Kontyn.':  dict(signal='SD_CONTINUATION', exit=dict(kind='levels', sl_col='SD_SL', trail_structural=True, sl_on_close=True)),
    'Strefy Popytu':dict(signal='SP_SIGNAL',       exit=dict(kind='levels', sl_col='SP_SL', tp_col='SP_TP',
                                                             be_after_atr=1.0, trail_atr=1.0, max_hold=30)),
}
```

2. **Interwał dzienny** dla tych legów – obecnie `SETTINGS_BASE['interval']='1w'`. Najprościej
   osobny przebieg (`data_1d`) lub pole `interval` w definicji legu.
3. W pętli sygnałów, po `add_candle_patterns`: `df = add_szczyty_dna(df, s); df = add_strefy_popytu(df, s)`.
   Maska dla nowych legów: `df[signal] == 1` **bez** filtrów `VOL_SIGNIFICANT`/`DOWNTREND_SHORT`
   (mają własną logikę; DOWNTREND_SHORT jest wręcz sprzeczny z „nie kupuj w trendzie spadkowym”).
4. `make_entries` – przenieść poziomy: `'sl_price': df[cfg['exit']['sl_col']].values[pos]`,
   analogicznie `tp_price`. Wejście na Open t+1 (jak teraz); jeśli Open t+1 już pod SL → pomiń sygnał.
5. `run_exit` – nowa gałąź `kind == 'levels'` → `level_exit_labels(...)`.
6. Baseline losowy: dla `levels` losowe wejścia potrzebują SL – użyć `entry × (1 − mediana SL% legu)`,
   żeby porównanie było uczciwe.

### 3.8 Wielkość pozycji

Notebook ma stałe `POSITION_PCT`. Dla SiD sens strategii to **ryzyko stałe**:
`pozycja% = min(risk_pct / sl_dist_pct, max_position_pct)` z `risk_pct = 1–4%`. Dodać opcję
`SIZING = 'fixed' | 'risk'` w configu notebooka; `pnl_pct = net_pct × pozycja% / 100`.
Dla SP ebook używa stałej kwoty – obecny model `fixed` pasuje bez zmian. Prowizja: ustawić
`COST_PCT = 0.5` (2 × 0,25%) dla porównania z liczbami z ebooka.

---

## 4. Pułapki

- **Look-ahead w swingach** – jedyne dopuszczalne pivoty to te potwierdzone zamknięciem do t (3.1).
  Test: wynik sygnału na świecy t nie może się zmienić po dopisaniu danych z t+1…t+n
  (`df.iloc[:t+1]` vs pełny df – porównać kolumny).
- **Look-ahead w profilu wolumenu** – okno do t−1, nigdy pełna historia.
- **Dane zero-wolumenowe** (FX, indeksy, `^VIX`) – Strefy Popytu nie mają sensu → wyłączyć leg
  dla `currencies`/`indexes`. SiD działa.
- **Dywidendy / splity** – ebook koryguje SL/TP o dywidendę. Sprawdzić, czy CSV z Yahoo są
  `auto_adjust` – jeśli tak, poziomy są spójne automatycznie.
- **Subiektywność SiD** – ebook przyznaje, że T1 vs T2 i dokładny SL ustala „Strefa Premium”.
  Nasze reguły to *jedna z* możliwych interpretacji; wyniki nie odtworzą 1:1 portfela Squabera.
- **Uniwersum** – SP był testowany na ~50 płynnych spółkach GPW. Na S&P 500 / krypto parametry
  (1%, 5%, RR 1,5) mogą wymagać zmiany; porównywać per rynek.
- **Wielokrotne testy** – dużo parametrów do kalibracji; trzymać hold-out (np. ostatnie 2 lata)
  i zmieniać jeden element naraz (to zresztą zalecenie samego ebooka, str. 46).

---

## 5. Kolejność prac i kryteria sukcesu

| Etap | Zakres | Kryterium „gotowe” |
|---|---|---|
| 1 | `core/swingi.py` + wizualizacja OPS/OPD na kilku spółkach (`odbicie/plot.py`) | Punkty zgadzają się z przykładami z ebooka (KGHM, Lotos – wybicie dopiero zamknięciem); test braku look-ahead przechodzi |
| 2 | `odbicie/level_exits.py` + testy jednostkowe na syntetycznych świecach (luka pod SL, SL i TP w jednej świecy, BE→trailing) | Zgodny format z `tbm.py`, wszystkie przypadki brzegowe pokryte |
| 3 | `szczyty_dna.py` + legi SiD w `main_strat` | Statystyki porównane z ebookiem: śr. SL ~10%, śr. czas ~116 dni, RR ~2 |
| 4 | `core/strefy.py` + wizualizacja stref | Strefy wizualnie sensowne; liczba aktywacji na spółkę/rok rozsądna (ebook: ~25 transakcji/mies. na ~50 spółek) |
| 5 | `strefy_popytu.py` + leg SP | Śr. SL ~3%, TP ~7%, czas ~8 dni; edge vs baseline losowy > 0 netto po kosztach |
| 6 | `core/plynnosc.py` + `defer_weird` | Porównanie z/bez odraczania SL na wynikach |
| 7 | Sizing ryzykiem, łączenie z istniejącymi legami (Hammer/RSI), meta-labeling z `TRADE_SCORING_IDEAS.md` | Krzywa kapitału portfela łączonego w sekcji 2 notebooka |

Najtańszy pierwszy krok z największą wartością: **etap 1 + 2** – detektor OPS/OPD i silnik wyjść
po poziomach przydadzą się też obecnej strategii Odbicie (np. SL pod ostatnim dołkiem zamiast
mnożnika ATR, trailing za OPD zamiast `active_trailing_sl`).
