# Jak dodać nowe tickery

## Gdzie są listy

Każdy rynek ma własny plik `tickers\<rynek>.txt`: **jeden symbol w linii**, bez przecinków i spacji.
Pipeline czyta tylko te sześć plików (to są „rynki”):

| Plik | Co tam wpisać | Format symbolu (jak na Yahoo Finance) |
|---|---|---|
| `sp500.txt` | akcje USA (nazwa jest historyczna, lista ma ok. 1600 spółek, nie tylko S&P 500) | `MSTR`, `BRK-B` (kropka z Yahoo zamieniona na myślnik) |
| `europe.txt` | akcje europejskie | z końcówką giełdy: `SAP.DE`, `AIR.PA`, `SHEL.L`, `ASML.AS` |
| `poland.txt` | GPW | `PKO.WA`, `CDR.WA` |
| `crypto.txt` | kryptowaluty | `BTC-USD`, `ETH-USD` |
| `currencies.txt` | waluty | `EURUSD=X` |
| `indexes.txt` | indeksy | `^GSPC`, `^NDX` |

Pozostałe pliki w `tickers\` (`ipos.txt`, `watchlist.txt`, `best_of_the_best.txt`, `sp500_large.txt` itd.)
to tylko grupy pomocnicze do notebooków. Dopisanie symbolu tam **nie** pobiera danych.

Symbol sprawdź na https://finance.yahoo.com: wpisz nazwę spółki i skopiuj dokładnie ten symbol, który Yahoo pokazuje
(razem z końcówką, np. `.DE`). Jeśli Yahoo nie zna symbolu, ticker trafi do kwarantanny (patrz niżej).

## Dodawanie krok po kroku

1. Otwórz właściwy plik, np. `tickers\sp500.txt`, i dopisz symbol w nowej linii.
   Listy USA są posortowane alfabetycznie (nie jest to wymagane, ale ułatwia szukanie).
   Sprawdź, czy symbolu jeszcze nie ma: `findstr /x "MSTR" tickers\sp500.txt`.
2. Pobierz dane tylko dla tego rynku. Skrypt pomija istniejące pliki, więc ściągnie wyłącznie nowe tickery:
   ```
   python scripts\download_all.py sp500
   ```
3. Dołóż historię tygodniową i miesięczną (też tylko dla nowych tickerów, istniejące są dociągane):
   ```
   python scripts\download_interval.py 1w sp500
   python scripts\download_interval.py 1M sp500
   ```
4. Dla akcji (sp500, europe, poland) dociągnij dane o spółce. Nowe spółki są brane w pierwszej kolejności:
   ```
   python scripts\fetch_fundamentals.py
   ```
5. Przelicz sygnały dla rynku:
   ```
   python scripts\find_data.py sp500
   ```
6. Sprawdź, że powstał plik `data_sp500\MSTR_1d.csv` (oraz `_1w.csv`, `_1M.csv`).
7. Wyślij do `tlustes`: `scripts\push_data.bat`.

Możesz też nic nie robić ręcznie: przy najbliższym automatycznym `run_all.bat` nowy ticker zostanie
pobrany i przeliczony. Kroki 2–6 służą do tego, żeby zobaczyć go od razu.

## Dodawanie wielu europejskich spółek naraz

Skrypt `scripts\fetch_europe_universe.py` sam szuka spółek na giełdach europejskich:
```
python scripts\fetch_europe_universe.py               # kandydaci → tickers\europe_candidates.csv (nic nie dopisuje)
python scripts\fetch_europe_universe.py --select 500  # wybiera 500 największych
python scripts\fetch_europe_universe.py --apply       # dopisuje kandydatów do europe.txt
```
Przejrzyj `europe_candidates.csv` przed `--apply`.

## Usuwanie i problemy

- **Usunięcie na stałe:** skasuj linię z `tickers\<rynek>.txt`. Pobrana historia zostaje w `all_data\`.
- **Kwarantanna:** ticker, dla którego Yahoo nie zwraca cen przez kilka dni z rzędu (zmiana nazwy, wycofanie
  z giełdy), ląduje w `tickers\quarantine.json` i jest pomijany (sprawdzany ponownie co 14 dni). Żeby go
  przywrócić od razu, usuń jego wpis (`"sp500/SYMBOL"`) z tego pliku.
- **Zmiana symbolu spółki** (np. rebranding): dopisz nowy symbol, stary usuń.
- **Ticker nie pobrał się:** zajrzyj do `scripts\download_failed.log`; najczęściej to zły symbol
  (brak końcówki giełdy) lub świeże IPO bez historii.
