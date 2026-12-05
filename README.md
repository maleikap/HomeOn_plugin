<p align="center">
  <img src="brand/homeon-logo.svg" alt="HomeOn" width="600">
</p>

<p align="center">
  Integracja HomeOn Automation dla Home Assistant
</p>

---

# HomeOn Automation for Home Assistant

Custom Home Assistant integration for a HomeOn controller connected through a local WebSocket server.

## Features

- Local push communication through WebSocket
- Relay outputs exposed as lights
- Blinds exposed as covers, including position control
- Temperature sensors
- Counters
- Automatic reconnection after a network or controller interruption
- Configuration through the Home Assistant user interface
- Installation and updates through HACS

## Installation through HACS

1. Put this repository on GitHub.
2. In HACS open **Integrations**.
3. Open the three-dot menu and choose **Custom repositories**.
4. Paste the GitHub repository address and select **Integration**.
5. Install **HomeOn Automation**.
6. Restart Home Assistant.
7. Go to **Settings → Devices & services → Add integration** and search for **HomeOn Automation**.
8. Enter the controller/server IP address and WebSocket port. The default port is `18080`.

## Manual installation

Copy `custom_components/homeon` to the Home Assistant configuration directory:

```text
/config/custom_components/homeon
```

Restart Home Assistant and add the integration from **Settings → Devices & services**.

## Repository preparation

Before publishing, replace `OWNER` in `custom_components/homeon/manifest.json` with your GitHub account or organization name. Optionally add the GitHub username to `codeowners`.

Use semantic GitHub release tags, for example:

```text
v2.0.0
```

## Diagnostics

Add this temporarily to `configuration.yaml` when debugging:

```yaml
logger:
  logs:
    custom_components.homeon: debug
```

## Protocol compatibility

The integration keeps the original HomeOn JSON commands and notifications:

- `get_aliases`
- `get_config`
- `set_output`
- `set_percent`
- `is_config`
- `is_output`
- `is_percent`
- `is_temperature`
- `is_counter`

The controller is currently queried using device address `1`, matching the original integration.

## USB–RS485 (PJON)

Na komputerze z konwerterem uruchom HomeOn Server 1.1.0 z opcją `--direct`.
Jeśli działa już jako usługa z tym konwerterem, użyj tej usługi.

```bash
./homeon_server-arm6 --serial-port /dev/serial/by-id/TWOJ_KONWERTER --tcp-port=9080 --direct
```

W Home Assistant dodaj **HomeOn Automation** i wybierz **USB–RS485 przez
HomeOn Server**. Podaj adres Raspberry Pi, port TCP `9080` i adresy modułów,
np. `6, 8, 9`. Port udostępniaj w zaufanej sieci lokalnej.

Każdy moduł ma sensor, którego stanem jest liczba aktywnych wyjść w odebranej
odpowiedzi. Atrybut `outputs` zawiera stany portów według ich numerów, np.
`{"0": true, "1": false}`. Integracja ponawia odczyt co około 30 sekund.
Gdy moduł przestanie odpowiadać, jego sensor będzie niedostępny.
Ten tryb wysyła wyłącznie żądanie odczytu `query_state`.

### Lokalny konwerter USB–RS485 bez mastera

Podłącz konwerter USB–RS485 do maszyny z Home Assistant i do magistrali
sterowników. Dodaj **HomeOn Automation → Lokalny konwerter USB–RS485**,
wybierz port (najlepiej `/dev/serial/by-id/…`) i wpisz adresy modułów.
Home Assistant zajmuje adres **PJON 253**, więc nie wpisuj go na liście modułów.
Port pracuje z parametrami **9600, 8N1**. Tryb lokalny wymaga wolnego portu
i odczytuje dane sterowników. Atrybuty `outputs`, `positions` i `inputs`
zawierają odpowiednio stany wyjść, pozycje rolet i ostatnie zdarzenia wejść.
Obsługiwane są również odpowiedzi kierowane na adres 1 przez starsze sterowniki,
z identyfikatorem pakietu PJON.

Tryb lokalny implementuje krótki format ramek PJON ThroughSerial i
potwierdzenie bajtem `0x06`, zgodnie z analizowanym firmware ATmega1284. Zgodność z konkretną wersją
oprogramowania sterowników wymaga sprawdzenia na magistrali. Gdy konfiguracja
nie odbierze stanów, dziennik Home Assistant pokaże liczbę odebranych bajtów,
poprawnych ramek i próbkę danych RX dla każdego adresu.

Po odebraniu stanu wyjścia tryb lokalny tworzy dla niego przełącznik
**Wyjście 1**, **Wyjście 2** itd. Nazwy numerują wyjścia od 1, a atrybut
`outputs` pokazuje numery kanałów z magistrali, zaczynające się od 0.
Po zmianie stanu integracja odpytuje moduł i aktualizuje przełącznik na
podstawie odpowiedzi. Moduły, które zgłaszają wyłącznie wejścia, nie mają
przełączników.

W trybie lokalnym moduł, który zgłasza dokładnie kanały pozycji 0, 1 i 2 bez
wyjść przekaźnikowych, jest traktowany jako sterownik trzech rolet.
Encje **Roleta 1–3** udostępniają polecenia otwarcia, zamknięcia i stop.
Potwierdzenie PJON oznacza odebranie polecenia przez moduł.

W trybie USB pozycja rolety pochodzi z ramki 0x07 i używa tej samej
skali co tryb WebSocket (0% zamknięta, 100% otwarta). Port pozostaje
otwarty, aby odbierać również zdarzenia fizycznych przycisków (ramki 0x08).
Każdy odpowiadający moduł ma sześć sensorów wejść z ostatnim kodem
zdarzenia. Przed pierwszym zdarzeniem stan wejścia jest nieznany.
Do automatyzacji reagujących na kolejne naciśnięcia, również z identycznym
kodem, użyj zdarzenia `homeon_rs485_input` z polami `module`, `channel`
(numer od 1) i `value` (kod z firmware).
