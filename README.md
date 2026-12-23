# Clivet CKN-XHE2i — integrazione Home Assistant

[![Validate](https://github.com/GiuseppeP96/ha-clivet-ckn-xhe2i/actions/workflows/validate.yml/badge.svg)](https://github.com/GiuseppeP96/ha-clivet-ckn-xhe2i/actions/workflows/validate.yml)
[![HACS Custom](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://hacs.xyz/)

Integrazione per la pompa di calore roof-top **Clivet CKN-XHE2i** (taglie 7.1, 10.1 e 14.2) tramite la porta BMS **Modbus RTU** su RS485. Espone l'unità come entità clima, le sue temperature e misure come sensori, i bit di stato come sensori binari e il codice di allarme mostrato sul display. Se abilitati, consente di comandare modo, setpoint e funzioni ECO e temperatura automatica.

La conformità alla [Integration Quality Scale](https://contributors.home-assistant.io/core/quality-scale/rules/) di Home Assistant fino al livello **Platinum** è documentata regola per regola in [`quality_scale.yaml`](custom_components/clivet_ckn_xhe2i/quality_scale.yaml).

**In fase di collaudo.** Scale verificate su un'unità taglia 14.2 (valori in unità intere); il significato di alcune sonde resta da confermare: vedi [Verifica sul campo](#verifica-sul-campo). Su quell'unità il registro 216 (portata d'aria richiesta) non risponde e viene escluso automaticamente.

## Dispositivi supportati

| Unità | Taglie | Note |
|---|---|---|
| Clivet CKN-XHE2i | 7.1, 10.1, 14.2 | la taglia viene letta dall'unità (registro 202) e compare nelle informazioni del dispositivo |

I componenti opzionali (umidificatore, sonda della qualità dell'aria, portata costante, trasduttori di pressione, bruciatore a gas o batteria ad acqua, resistenze, secondo compressore) sono supportati se presenti: vedi [Componenti opzionali](#componenti-opzionali).

## Casi d'uso

- Supervisione della centrale: modo, temperature, umidità, CO2, stato di compressori, ventilatori e sbrinamento.
- Notifiche sugli allarmi con il codice del display (E2, P1, C3…).
- Controllo da Home Assistant di modo e setpoint, per esempio con programmazioni orarie o in base all'occupazione.
- Replica sul Home Assistant remoto tramite il mirror MQTT, senza VPN.

## Prerequisiti

- Home Assistant 2026.12.0 o successivo.
- Collegamento RS485 alla porta BMS dell'unità: adattatore USB/seriale sull'host di Home Assistant oppure convertitore Ethernet/RS485 (Modbus TCP o RTU su TCP).
- L'unità comunica solo a **9600 8N1**. L'indirizzo è l'impostazione dell'encoder «NET ADDRESS» **+ 1** (di fabbrica encoder 0, indirizzo 1); dopo averlo cambiato l'unità va spenta e riaccesa.
- **Solo per i comandi:** nel menu Assistenza → password → parametri di funzionamento, impostare `05 EnOnOff = 2` e `06 EnMode = 2`. Con `EnOnOff = 2` l'unità è controllata da remoto: il pannellino **non può più spegnerla** (mostra che l'unità è comandata da remoto), quindi accensione e spegnimento passano solo da Home Assistant.

## Installazione

1. HACS → menu ⋮ → **Repository personalizzati** → `https://github.com/GiuseppeP96/ha-clivet-ckn-xhe2i`, categoria **Integrazione**.
2. Installa «Clivet CKN-XHE2i» e riavvia Home Assistant.
3. **Impostazioni → Dispositivi e servizi → Aggiungi integrazione → Clivet CKN-XHE2i.**

### Parametri di configurazione

| Campo | Descrizione |
|---|---|
| Nome | Nome del dispositivo in Home Assistant. |
| Indirizzo Modbus | Encoder «NET ADDRESS» + 1, 1–247. |
| Tipo di connessione | `serial` (RS485 diretto), `tcp` (Modbus TCP) oppure `rtu_tcp` (frame RTU su TCP, tipico dei convertitori seriali). |
| Abilita i comandi | Disattivato di default: l'integrazione legge soltanto. Attivandolo compaiono gli interruttori e i setpoint e l'entità clima accetta i comandi. |
| Porta seriale | Solo per `serial`; la velocità è fissa a 9600. |
| Host, porta TCP | Solo per `tcp` e `rtu_tcp`: velocità e parità (9600 8N1) si impostano sul convertitore. |

Prima di creare la voce l'integrazione legge una volta l'unità, **senza scrivere nulla**. La stessa unità (connessione e indirizzo) non può essere configurata due volte. **Riconfigura** (menu ⋮ della voce) permette di cambiare tutti i parametri, compresa l'abilitazione dei comandi.

### Opzioni

- **Polling**: intervallo di lettura, 5–3600 s (predefinito 30 s). Ogni lettura sono 2 richieste: registri 0–6 e 200–236.
- **Mirror MQTT**: vedi la sezione dedicata.

## Entità

### Clima

L'entità clima porta il nome del dispositivo.

| Attributo | Registro | Note |
|---|---|---|
| Modo (off / raffrescamento / riscaldamento) | 0 | 8 = off, 1 = raffrescamento, 2 = riscaldamento. **Standby (0)** viene mostrato come «off», con l'attributo `mode_setting: standby` |
| Setpoint | 1 | 16–28 °C |
| Preset (nessuno / eco) | 5 | stesso registro dell'interruttore «Modalità ECO», che resta disponibile; anche via mirror MQTT |
| Temperatura attuale | 217 (T1) | sonda di ripresa, da confermare |
| Umidità attuale | 230 (URin) | solo con sonda di umidità di ripresa |
| Azione | 204, 203 | off, sbrinamento, raffrescamento/riscaldamento (compressore, resistenza o bruciatore attivi), ventilazione, inattivo |

### Sensori

| Sensore | Registro | Categoria | Note |
|---|---|---|---|
| Modo di funzionamento | 203 | — | off, standby, raffrescamento, riscaldamento |
| Codice di allarme | 215 | — | codice del display (E2, P1…) o «OK»; attributo `description` dalla tabella del manuale |
| Temperatura T1, Tc, T2, T3, T4, TP1, TP2, TF1, TF2, T2B, Tw | 217–227 | — | °C; −25…70 (TP1 e TP2: −25…150, perché in marcia superano i 70 °C del manuale; TF: 0…140). **Tc** è disabilitata di default: legge 0 se la sonda della tastiera non è abilitata |
| Umidità di ripresa / esterna | 230 / 231 | — | % |
| CO2 | 232 | — | ppm, 0…2000 |
| Pressione Pfin / Pfout | 228 / 229 | — | Pa, 0…2000 |
| Portata d'aria | 212 | disabilitato | m³/h; vale sempre 0 senza l'opzione portata costante |
| Portata d'aria richiesta | 216 | diagnostica | m³/h |
| Corrente e frequenza compressore A / B | 205–208 | diagnostica | A, Hz |
| Passi valvola EXV | 209 | diagnostica | |
| Velocità ventilatore esterno | 210 | diagnostica | % (sale con la frequenza del compressore, 75–85% in riscaldamento) |
| Uscita ventilatore di mandata / espulsione, serranda, riscaldamento ausiliario, umidificatore | 211, 213, 214, 234, 235 | diagnostica | % |

### Sensori binari (registro 204)

| Sensore | Bit | Categoria | Predefinito |
|---|---|---|---|
| Unità in funzione | 0 | — | abilitato |
| Allarme | 9 | — | abilitato |
| Sbrinamento | 5 | — | abilitato |
| ECO attivo | 8 | — | abilitato |
| Compressore 1 | 1 | diagnostica | abilitato |
| Ventilatore interno | 6 | diagnostica | abilitato |
| Compressore 2, resistenza elettrica, bruciatore a gas o batteria ad acqua, umidificatore | 2, 3, 4, 7 | diagnostica | disabilitato (componenti opzionali) |

### Comandi (solo con «Abilita i comandi»)

| Entità | Registro | Predefinito |
|---|---|---|
| Clima: modo e setpoint | 0, 1 | — |
| Modalità ECO | 5 | abilitato |
| Temperatura automatica | 4 | abilitato |
| Setpoint umidità (%) | 2 | disabilitato |
| Setpoint portata d'aria (m³/h) | 3 | disabilitato |
| Setpoint qualità dell'aria (ppm) | 6 | disabilitato |

Ogni scrittura usa FC06 ed è confermata rileggendo il registro.

- L'unità applica il comando poco dopo averlo ricevuto: la rilettura viene ripetuta per circa 3 secondi.
- Dietro un gateway affollato la risposta alla scrittura può andare persa: in quel caso decide la rilettura. Se il valore non compare, la scrittura viene rinviata, fino a 3 invii in tutto; è sicuro perché ogni comando scrive un valore assoluto.
- Ogni lettura senza risposta viene ritentata fino a 3 volte, a mezzo secondo di distanza, prima di considerarla fallita.
- Se l'unità rifiuta la scrittura compare un errore che ricorda di verificare `EnOnOff = 2` ed `EnMode = 2`. Se il valore non cambia compare «non confermato»; se in più l'unità non ha mai risposto, «scrittura non riuscita».
- Dopo qualsiasi errore l'unità viene riletta, così le entità mostrano lo stato reale.
- Con i comandi disabilitati l'entità clima resta visibile ma rifiuta i comandi.

### Componenti opzionali

- I **sensori** dei componenti opzionali vengono creati solo quando l'unità riporta un valore valido per la prima volta, anche dopo l'installazione e senza ricaricare l'integrazione. Un valore fuori dall'intervallo valido (come quello di una sonda assente) rende il sensore non disponibile.
- I **bit di stato** e i **setpoint** dei componenti opzionali esistono ma sono disabilitati: si abilitano da Impostazioni → Entità.
- L'unità segnala un componente non installato con i valori **29999** (sonde di temperatura e umidità) e **32768** (pressioni e CO2): vengono sempre considerati «non disponibile».
- Intervalli validi: quelli del manuale; dove il manuale non li indica (portata, correnti, frequenze, valvola, ventilatore esterno) sono limiti di plausibilità (20 000 m³/h, 100 A, 200 Hz, 5000 passi, 100%).

### Registri rifiutati

Alcune unità rifiutano le letture lunghe, oppure **non rispondono affatto** per i registri che non gestiscono. Se l'unità non restituisce un blocco, l'integrazione lo rilegge a gruppi di 8 registri; se non restituisce un gruppo, legge i suoi registri uno per uno e salta quelli mancanti, le cui entità non vengono create.

- Una mancata risposta viene trattata così solo se l'unità ha già risposto nella stessa lettura; se non risponde alla prima richiesta, l'unità è considerata spenta o scollegata.
- I registri **rifiutati** (eccezione Modbus) vengono riprovati circa ogni ora (ogni 120 letture); quelli **senza risposta** restano esclusi fino al successivo ricaricamento dell'integrazione, perché ognuno costa un timeout di 3 secondi.
- La prima lettura dopo l'installazione può quindi richiedere fino a circa un minuto. Quanto appreso viene **salvato** e riusato ai riavvii successivi, che tornano rapidi; viene dimenticato cambiando indirizzo o connessione con Riconfigura, o eliminando la voce.
- Il test di connessione del form legge soltanto i registri 0–6.
- Log e diagnostica riportano cosa manca: `split_blocks`, `refused_registers`, `silent_registers` e `last_refusal`.

### Allarmi e riparazioni

- Mentre l'unità segnala un allarme compare una **riparazione** «allarme E2» con la descrizione del manuale; sparisce quando l'allarme rientra.
- Dopo 5 letture consecutive fallite compare una riparazione «non risponde» o «rifiuta la lettura».
- Una lettura fallita ogni tanto non cambia nulla: le entità tengono gli ultimi valori e nel log compare un avviso. Se falliscono **3 letture di fila** (circa un minuto e mezzo con l'intervallo predefinito) tutte le entità diventano non disponibili; l'evento viene registrato una volta nel log, e una volta al ritorno.

## Verifica sul campo

Il manuale non indica scale né codifica dei valori negativi. L'integrazione legge tutti i valori in unità intere (per esempio 24 = 24 °C), coerentemente con gli intervalli del manuale (setpoint 16–28 °C), e interpreta le temperature come interi con segno.

1. Installa l'integrazione **senza** abilitare i comandi.
2. Scarica la **diagnostica** (menu del dispositivo → Scarica diagnostica): la sezione `registers` contiene il valore grezzo, con segno ed esadecimale di ogni registro.
3. Confronta con il display dell'unità: setpoint (registro 1), temperatura di ripresa, correnti e frequenze del compressore (205, 207), umidità e CO2 se presenti.
4. Se un valore è 10 volte troppo grande (per esempio 245 invece di 24,5 °C), la scala va corretta in [`protocol.py`](custom_components/clivet_ckn_xhe2i/protocol.py) o [`sensor.py`](custom_components/clivet_ckn_xhe2i/sensor.py): è una riga per valore.
5. Annota quali sonde riportano valori e a cosa corrispondono: il manuale non spiega T1, Tc, T2, T3, T4, TP, TF e Tw. L'ipotesi è la seguente.

   | Sonda | Probabile significato |
   |---|---|
   | T1 | aria di ripresa |
   | T2, T2B | batteria interna |
   | T3 | batteria esterna |
   | T4 | aria esterna |
   | TP1, TP2 | mandata compressori |
   | TF1, TF2 | aria di mandata o resistenze |
   | Tw | batteria ad acqua |
   | Tc | da verificare |

6. Solo dopo, se vuoi comandare l'unità: imposta `EnOnOff = 2` ed `EnMode = 2`, abilita i comandi con Riconfigura e prova un cambio di setpoint.

## Esempi di automazione

Notifica di allarme con il codice del display:

```yaml
automation:
  - alias: "Allarme roof-top"
    triggers:
      - trigger: state
        entity_id: sensor.clivet_ckn_xhe2i_codice_di_allarme
    conditions:
      - condition: template
        value_template: "{{ trigger.to_state.state not in ['OK', 'unavailable', 'unknown'] }}"
    actions:
      - action: notify.notify
        data:
          message: >
            Roof-top in allarme {{ trigger.to_state.state }}:
            {{ state_attr('sensor.clivet_ckn_xhe2i_codice_di_allarme', 'description') }}
```

Spegnimento serale (con i comandi abilitati):

```yaml
automation:
  - alias: "Roof-top off alle 20"
    triggers:
      - trigger: time
        at: "20:00:00"
    actions:
      - action: climate.set_hvac_mode
        target:
          entity_id: climate.clivet_ckn_xhe2i
        data:
          hvac_mode: "off"
```

Spegnimento locale da un pulsante (con `EnOnOff = 2` il pannellino non può spegnere l'unità). Il pulsante è un qualsiasi ingresso visto da Home Assistant, ad esempio un ingresso digitale di un modulo Waveshare:

```yaml
automation:
  - alias: "Roof-top off dal pulsante"
    triggers:
      - trigger: state
        entity_id: binary_sensor.pulsante_roof_top
        to: "on"
    actions:
      - action: climate.set_hvac_mode
        target:
          entity_id: climate.clivet_ckn_xhe2i
        data:
          hvac_mode: "off"
```

## Mirror MQTT per un Home Assistant remoto (opzionale)

Da Opzioni → «Mirror MQTT» l'integrazione pubblica le proprie entità su un broker MQTT con TLS e accetta i comandi dal broker. Il funzionamento e i campi sono gli stessi delle altre integrazioni ([dettagli nel README del temperature collector](https://github.com/GiuseppeP96/ha-temperature-collector#mirror-mqtt-per-un-home-assistant-remoto-opzionale)). Per questa integrazione:

- Clima, sensori, sensori binari, interruttori e setpoint abilitati vengono replicati; con i comandi abilitati si possono usare anche dal cloud.
- Le entità di diagnostica (compressori, ventilatori, valvola, uscite) vengono replicate solo attivando «Replica le entità di diagnostica». Allarme e codice di allarme non sono diagnostica e vengono sempre replicati.

## Limitazioni note

- **Scale e significato delle sonde da confermare** sul campo: vedi sopra.
- **Standby** non ha un modo corrispondente in Home Assistant: viene mostrato come «off» (attributo `mode_setting: standby`) e non si può impostare da Home Assistant.
- Con i comandi BMS abilitati (`EnOnOff = 2`) il pannellino non può spegnere l'unità: per uno spegnimento locale usa un pulsante collegato a Home Assistant (vedi gli esempi di automazione).
- La velocità della ventola non è comandabile via BMS: la percentuale di mandata (`FanSpeedOutMand`) si imposta dal pannellino e da Modbus si legge soltanto (registro 211). Il setpoint di portata (registro 3) funziona solo con l'opzione portata costante; senza, l'unità rifiuta la scrittura.
- Programmi orari, password e parametri di assistenza dell'unità non sono accessibili via BMS.
- La linea RS485 ammette un solo master: non collegare in parallelo il BMS e un altro supervisore sulla stessa porta.
- L'unità non è rilevabile automaticamente: indirizzo e connessione vanno inseriti a mano.

## Risoluzione dei problemi

| Sintomo | Cosa controllare |
|---|---|
| «Impossibile comunicare» | Porta seriale o convertitore a 9600 8N1, indirizzo = encoder + 1, fili A/B, alimentazione. Dopo aver cambiato l'encoder l'unità va spenta e riaccesa. |
| «Rifiuta la lettura» / «rifiuta tutti i registri» | L'unità risponde ma rifiuta ogni registro: verifica che il cavo sia sulla porta BMS e l'indirizzo. Il codice di eccezione Modbus è nel log (`custom_components.clivet_ckn_xhe2i`). |
| «L'unità ha rifiutato la scrittura» | `EnOnOff = 2` ed `EnMode = 2` non impostati, oppure valore fuori dai limiti dell'unità. |
| Scritture o letture che falliscono spesso con «No response received» dietro un convertitore Ethernet/RS485 | Il convertitore aspetta la risposta dell'unità troppo poco: porta il suo timeout di istruzione (ad esempio «Instruction Time out») ad almeno 1000 ms, restando sotto i 3 s dell'integrazione. |
| «I comandi sono disabilitati» | Abilita i comandi con Riconfigura. |
| Un sensore atteso non compare | Il componente non è presente o la sonda riporta un valore fuori intervallo: controlla il registro nella diagnostica. |
| Valori 10 volte troppo grandi | Scala da correggere: vedi [Verifica sul campo](#verifica-sul-campo). |

Per segnalare un problema allega la diagnostica e il log con:

```yaml
logger:
  logs:
    custom_components.clivet_ckn_xhe2i: debug
    pymodbus: info
```

## Rimozione

1. **Impostazioni → Dispositivi e servizi → Clivet CKN-XHE2i →** menu ⋮ della voce **→ Elimina.** L'unità resta nello stato in cui si trova. Se il mirror MQTT è attivo, le entità vengono rimosse anche dall'Home Assistant remoto.
2. Per disinstallare il codice: HACS → Clivet CKN-XHE2i → **Rimuovi**, poi riavvia Home Assistant.

## Sviluppo

```sh
pip install -r requirements_test.txt
python -m mypy custom_components
python -m pytest --cov=custom_components/clivet_ckn_xhe2i
```

`modbus_line.py` e `cloud_mqtt.py` sono copie di [ha-shared](https://github.com/GiuseppeP96/ha-shared): si modificano lì e si copiano con `sync.sh`. La CI verifica che le copie siano identiche.
