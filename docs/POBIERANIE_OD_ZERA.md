# Jak pobrać wszystkie dane od zera

Dla nowego komputera, na którym nie ma jeszcze folderów `all_data\` ani `data_*\`.
Zakładam, że kod jest już w `C:\data-pipeline` i że `pip install -r requirements.txt` się udał
(patrz [KOMPUTER_24H.md](KOMPUTER_24H.md)). Wszystkie komendy w PowerShell lub cmd, w folderze `C:\data-pipeline`.

**Uwaga: nie uruchamiaj od razu `run_all.bat`.** Jego ostatni krok wysyła dane do repo `tlustes` i zastępuje
tam wszystko tym, co jest lokalnie. Na pustym komputerze wysłałbyś niepełne dane. Zrób najpierw kroki 1–7,
sprawdź wynik, dopiero potem krok 8.

## Kroki (każdy kończy się, zanim zaczniesz następny)

| # | Komenda | Co robi | Czas (orientacyjnie) |
|---|---|---|---|
| 1 | `python scripts\download_all.py` | Ostatnie 2500 świec dziennych dla wszystkich tickerów z `tickers\*.txt` → `all_data\` | 30–90 min |
| 2 | `python scripts\download_interval.py 1w --full` | Pełna historia tygodniowa | 30–60 min |
| 3 | `python scripts\download_interval.py 1M --full` | Pełna historia miesięczna | 30–60 min |
| 4 | `python scripts\market_breadth.py` | Szerokość rynku → `market\` | kilka min |
| 5 | `python scripts\fetch_fundamentals.py` | Dane o spółkach → `fundamentals\`. Jeden przebieg trwa max 8 min, więc **powtarzaj** | 8 min × wiele |
| 6 | `python scripts\snapshot_estimates.py` | Historia prognoz analityków | kilka min |
| 7 | `python scripts\find_data.py` | Liczy sygnały i buduje `data_*\` oraz `signals.csv` | 10–30 min |
| 8 | `scripts\push_data.bat` | Wysyła do `tlustes` (dopiero po sprawdzeniu, patrz niżej) | kilka min |

Czasy zależą od internetu i limitów Yahoo; to szacunki, nie pomiary.

### Uwagi do kroków
- **Krok 1 można przerwać i wznowić.** Skrypt nie nadpisuje istniejących plików (`OVERWRITE = False`),
  więc po przerwaniu wystarczy uruchomić go jeszcze raz. Tylko wybrane rynki:
  `python scripts\download_all.py currencies indexes` (rynki: sp500, europe, crypto, poland, currencies, indexes).
- **Kroki 2 i 3** też da się zawęzić do rynków: `python scripts\download_interval.py 1M sp500 crypto --full`.
- **Krok 5**: uruchamiaj w kółko, aż w `fundamentals\` będzie plik dla (prawie) każdej spółki. Za każdym razem
  bierze te, których jeszcze nie ma. Można to puścić w pętli:
  `for /l %i in (1,1,15) do python scripts\fetch_fundamentals.py`
- Jeśli Yahoo zwraca masowo błędy (limit zapytań), poczekaj godzinę i uruchom krok ponownie.
  Gdy nie pomaga: `pip install -U yfinance` i spróbuj jeszcze raz.
- Tickery, które nie mają danych, trafiają do `tickers\quarantine.json` i są pomijane (to normalne).
  Listy błędów: `scripts\download_failed.log`.

## Jak sprawdzić, że dane są kompletne (przed krokiem 8)

```
dir all_data /s /b | find /c ".csv"
dir data_sp500 | find /c "_1d.csv"
dir fundamentals\sp500 | find /c ".json"
```
- liczba plików `_1d.csv` w `data_sp500` powinna być zbliżona do liczby linii w `tickers\sp500.txt`
  (analogicznie dla europe, poland, crypto, currencies, indexes),
- istnieją `signals.csv` i `fundamentals.csv`,
- porównaj z repo `tlustes`: ta sama (lub zbliżona) liczba plików w każdym folderze `data_*`.

Dopiero gdy się zgadza: `scripts\push_data.bat` (zapyta o pauzę na końcu; z `auto` bez pauzy).

## Od tego momentu: codzienne aktualizacje

Dalej wystarczy `scripts\run_all.bat` (dociąga tylko nowe świece). Jak to uruchamiać samo:
[AUTOSTART_CODZIENNIE.md](AUTOSTART_CODZIENNIE.md).
