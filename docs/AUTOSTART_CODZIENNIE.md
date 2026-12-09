# Jak ustawić automatyczne uruchamianie codziennie (Windows)

Zakładam, że dane są już pobrane od zera ([POBIERANIE_OD_ZERA.md](POBIERANIE_OD_ZERA.md)) i że ręczne
`scripts\run_all.bat` kończy się `Exit code: 0`. Kod leży w `C:\data-pipeline` (jeśli gdzie indziej, zmień ścieżki).

## 1. Sprawdź ręcznie tryb bez pauz

```
C:\data-pipeline\scripts\run_all.bat auto
```
`auto` = bez pytań i pauz, tak jak zrobi to harmonogram.
(`run_all.bat auto shutdown` dodatkowo wyłącza komputer 5 minut po końcu; anulowanie: `shutdown /a`.)

## 2. Utwórz zadanie w Harmonogramie zadań

Najprościej jedną komendą (PowerShell). Godzina 23:30: giełdy w USA zamykają się ok. 22:00 czasu polskiego,
więc świece dnia są już gotowe:

```
schtasks /create /tn "TomStocks data" /sc daily /st 23:30 /rl limited /f /tr "cmd /c C:\data-pipeline\scripts\run_all.bat auto >> C:\data-pipeline\scripts\run_all.log 2>&1"
```

Sprawdzenie, że zadanie jest: `schtasks /query /tn "TomStocks data"`.

## 3. Ustaw warunki (ważne, bez tego zadanie często się nie uruchamia)

Win+R → `taskschd.msc` → Biblioteka Harmonogramu zadań → „TomStocks data” → Właściwości:
- **Ogólne**: zostaw „Uruchom tylko wtedy, gdy użytkownik jest zalogowany” (potrzebne do powiadomień
  o błędach) albo wybierz „Uruchom niezależnie od tego, czy użytkownik jest zalogowany” i podaj hasło.
- **Warunki**: odznacz „Uruchom zadanie tylko, jeśli komputer korzysta z zasilania sieciowego”;
  zaznacz „Wybudź komputer, aby uruchomić to zadanie”, jeśli komputer może zasypiać.
- **Ustawienia**: zaznacz „Uruchom zadanie jak najszybciej po pominięciu zaplanowanego uruchomienia”
  oraz „Jeśli zadanie jest uruchomione, nie uruchamiaj nowego wystąpienia”. Limit czasu wykonania ustaw
  na 6 godzin (domyślne 72 godz. jest zbyt długie).

## 4. Komputer ma być dostępny

- Wyłącz usypianie przy zasilaniu: `powercfg /change standby-timeout-ac 0`
- Wyłącz automatyczne restarty po aktualizacjach w godzinach pracy zadania (Windows Update → Godziny aktywności).
- Po restarcie komputera zadanie samo dalej będzie działać, o ile użytkownik się zaloguje
  (albo wybrano opcję „niezależnie od zalogowania”).

## 5. Test

```
schtasks /run /tn "TomStocks data"
```
Po zakończeniu sprawdź:
- `scripts\run_all.log`: pełny zapis, na końcu `Exit code: 0`,
- `scripts\run_history.log`: jedna linia na przebieg (OK albo lista kroków, które padły),
- nowy commit w https://github.com/sztunter2/tlustes.

## 6. Na co uważać

- Przy błędzie pojawia się powiadomienie Windows. Jeśli poprzedni przebieg się nie skończył
  (zabrakło prądu), następny zapisze w historii `INTERRUPTED`.
- Gdy Yahoo przestaje odpowiadać: `pip install -U yfinance`, ręcznie `scripts\run_all.bat`, a gdy działa,
  zaktualizuj wersję w `requirements.txt`.
- Nie uruchamiaj pipeline równocześnie na dwóch komputerach z wysyłaniem do `tlustes`: ostatni wysyłający
  nadpisze dane drugiego. Na jednym z nich wyłącz zadanie: `schtasks /change /tn "TomStocks data" /disable`.
- Aktualizacja kodu: `cd C:\data-pipeline` i `git pull`.
- Usunięcie zadania: `schtasks /delete /tn "TomStocks data" /f`.
