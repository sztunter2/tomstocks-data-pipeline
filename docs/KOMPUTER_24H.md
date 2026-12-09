# Data-pipeline na komputerze, który działa cały dzień

Cel: komputer sam pobiera dane, liczy sygnały i wysyła je do repo `sztunter2/tlustes`, bez Twojego udziału.
Skrypt `scripts/run_all.bat auto` robi całość (8 kroków) bez pauz. Wystarczy, że ktoś go uruchomi o stałej porze.

Dalsze poradniki:
- [POBIERANIE_OD_ZERA.md](POBIERANIE_OD_ZERA.md): jak pobrać wszystkie dane na pustym komputerze,
- [AUTOSTART_CODZIENNIE.md](AUTOSTART_CODZIENNIE.md): jak ustawić codzienne uruchamianie.
- [DODAWANIE_TICKEROW.md](DODAWANIE_TICKEROW.md): jak dodać nowe tickery.

## 1. Jednorazowa instalacja (Windows)

1. **Python 3.13** z python.org. Przy instalacji zaznacz „Add python.exe to PATH”.
2. **Git** z git-scm.com.
3. **Repo z kodem** (publiczne):
   ```
   git clone https://github.com/sztunter2/tomstocks-data-pipeline.git C:\data-pipeline
   cd C:\data-pipeline
   pip install -r requirements.txt
   ```
   TA-Lib na Windows: pobierz wheel z https://github.com/cgohlke/talib-build/releases (wersja pod Python 3.13)
   i zainstaluj `pip install <plik>.whl`, potem dopiero `pip install -r requirements.txt`.
4. **Logowanie do GitHuba** (żeby `push_data.bat` mógł wysyłać do `tlustes`):
   ```
   winget install GitHub.cli
   gh auth login
   gh auth setup-git
   ```
   Konto musi mieć prawo zapisu do `sztunter2/tlustes`.
5. **Pierwsze uruchomienie ręcznie** (trwa długo, pobiera całą historię):
   ```
   scripts\run_all.bat
   ```
   Sprawdź, że na końcu jest `Exit code: 0` i że w `tlustes` pojawił się nowy commit.

## 2. Automatyczne uruchamianie codziennie

W PowerShell (jako zwykły użytkownik) wpisz, zmieniając godzinę. Najlepiej po zamknięciu giełdy w USA
(zamknięcie ok. 22:00 czasu polskiego), np. 23:30:

```
schtasks /create /tn "TomStocks data" /sc daily /st 23:30 /rl limited /f /tr "cmd /c C:\data-pipeline\scripts\run_all.bat auto >> C:\data-pipeline\scripts\run_all.log 2>&1"
```

Potem otwórz Harmonogram zadań (Task Scheduler), zadanie „TomStocks data” → Właściwości:
- zakładka **Warunki**: odznacz „Uruchom tylko, jeśli komputer korzysta z zasilania sieciowego”
  i dodaj/odznacz „Wybudź komputer, aby uruchomić to zadanie”, jeśli ma się budzić ze snu,
- zakładka **Ustawienia**: zaznacz „Uruchom zadanie jak najszybciej po pominięciu zaplanowanego uruchomienia”.

Test: `schtasks /run /tn "TomStocks data"`, potem zajrzyj do `scripts\run_all.log` i `scripts\run_history.log`.

## 3. Żeby komputer nie zasypiał

Ustawienia → System → Zasilanie → ekran i uśpienie: „Uśpienie” = Nigdy (przy zasilaniu z sieci).
Albo w PowerShell: `powercfg /change standby-timeout-ac 0`.
Dobrze też włączyć automatyczne logowanie albo zostawić komputer zalogowany (zadanie z `/rl limited`
działa tylko, gdy użytkownik jest zalogowany).

## 4. Jak sprawdzić, że działa

- `scripts\run_history.log`: jedna linia na przebieg (OK albo lista kroków, które padły).
- Przy błędzie skrypt pokazuje powiadomienie Windows; jeśli poprzedni przebieg się nie skończył
  (np. wyłączony prąd), następny zapisze `INTERRUPTED`.
- Nowy commit w https://github.com/sztunter2/tlustes po każdym przebiegu.

## 5. Gdy Yahoo przestanie odpowiadać

`pip install -U yfinance`, uruchom `scripts\run_all.bat` ręcznie, a jeśli działa, zmień wersję w `requirements.txt`.

## 6. Aktualizacja kodu na tym komputerze

```
cd C:\data-pipeline
git pull
```
(można dopisać `git pull` na początku zadania, jeśli kod ma się aktualizować sam).
