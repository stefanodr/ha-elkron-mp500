# Elkron MP500 (IT500WEB) per Home Assistant

🇬🇧 [English](README.md) · 🇮🇹 Italiano

Integrazione personalizzata, **locale** (nessun cloud), per le centrali antifurto **Elkron MP500** con il modulo di rete **IT500WEB**. Mostra gli ingressi della centrale come sensori, mostra lo stato dell'impianto e permette di **inserire e disinserire tutto l'impianto** da Home Assistant.

Progetto indipendente: **non è affiliato né approvato da Elkron/Urmet**. Il protocollo del modulo IT500WEB non è pubblico: l'integrazione è basata sull'analisi del traffico di rete di Hi-Connect e del Web Server. Usala a tuo rischio e, prima di fidarti dei comandi, provali con l'impianto sotto controllo.

## Cosa fa

- **Sensori degli ingressi.** Un sensore binario per ogni ingresso che la centrale riporta. Il numero non è fisso: viene letto dalla centrale (4, 8, 16... ingressi, cablati e wireless), quindi si adatta al tuo impianto.
- **Nomi.** Se fornisci una sola volta utente e password del Web Server, l'integrazione legge i nomi degli ingressi e dei settori dalla centrale. Se un ingresso non ha nome nella centrale, o non dai le credenziali, si chiama semplicemente **Ingresso 1, Ingresso 2, ...** e puoi rinominarlo a mano dalle opzioni.
- **Settori.** Ogni sensore ha l'attributo `settori` con i settori a cui appartiene (se letti dalla centrale).
- **Entità `Sistema`** (pannello di allarme): `Disattivato` / `Fuori casa` (inserito) e i comandi **inserisci** e **disinserisci**. In questa versione si inserisce e disinserisce **sempre tutto l'impianto**.
- **Locale.** Nessun account o cloud. Il modulo deve essere raggiungibile in rete dalla macchina di Home Assistant.

## Codice di disinserimento (facoltativo)

In **Impostazioni → Dispositivi e servizi → Elkron MP500 → Configura** puoi impostare un codice numerico di 6 cifre, scelto da te. Non è il codice utente né tecnico della centrale: vale solo in Home Assistant. Se impostato, Home Assistant lo chiede prima di disinserire (dashboard, script, assistenti vocali); l'inserimento resta senza codice. Il codice è salvato solo come hash con salt. Dopo 5 errori consecutivi il disinserimento è bloccato per 5 minuti. Per toglierlo spunta "Togli il codice di disinserimento".

È un blocco software: non protegge dai disinserimenti fatti con app, web o tastiera della centrale.

## Card per la dashboard (facoltativa)

In [`examples/dashboard_card.yaml`](examples/dashboard_card.yaml) c'è una card pronta: display con lo stato, pulsanti INSERISCI e DISINSERISCI e un riquadro per ogni ingresso con nome, stato e ultima variazione (toccando un riquadro si apre lo storico). Il display usa il carattere *VT323* di Google Fonts (il browser lo scarica da internet; senza connessione usa un carattere monospazio). Richiede quattro componenti da installare prima da HACS → Frontend: **button-card** (custom-cards/button-card), **stack-in-card** (custom-cards/stack-in-card), **card-mod** (thomasloven/lovelace-card-mod) e **Browser Mod** (thomasloven/hass-browser_mod; richiede anche l'integrazione omonima). Come usarla: Dashboard → Modifica → Aggiungi scheda → **Manuale** → incolla il contenuto del file. Se la tua centrale ha meno ingressi cancella i riquadri in più.

Se hai impostato il codice, DISINSERISCI apre un **tastierino numerico** (servizi `elkron_mp500.keypad_press` e `keypad_submit`): le cifre restano solo in memoria nell'integrazione e si azzerano dopo 30 secondi. Con il codice giusto il popup si chiude da solo; con quello sbagliato resta aperto con l'errore. Se hai impostato il codice di disinserimento viene controllato, altrimenti il disinserimento parte comunque. Senza codice impostato disinserisce direttamente, dopo una conferma.

## Cosa NON fa (per ora)

- Inserimento **parziale** o per singolo settore, scenari e uscite.
- Storico eventi della centrale.
- Il codice utente della centrale non è usato: il codice di disinserimento è solo quello di Home Assistant (vedi "Codice di disinserimento").

## Requisiti

- Centrale Elkron MP500 con modulo IT500WEB collegato alla rete, con **IP fisso** (consigliato: prenotazione sul router).
- Home Assistant recente (provata con la 2026.10; i test automatici con la 2026.2).
- Il servizio TCP del modulo sulla porta TCP predefinita.

## Prima di installare: niente notifiche cloud mentre è connessa

Finché l'integrazione è connessa, la centrale **smette di inviare notifiche al cloud Elkron** (e-mail e push dell'app Hi-Connect, per inserimento, disinserimento **e allarmi veri**): la centrale riporta `sendcloud: false` finché la sessione locale è aperta. Con l'integrazione spenta o in pausa tornano. Quindi non affidarti all'app Elkron per gli avvisi di intrusione: usa l'entità **`event.elkron_mp500_allarme`** (`alarm_triggered`) o il blueprint `intrusion_alert`, che funzionano anche con l'inserimento parziale. Mettere in pausa la connessione (`switch.elkron_mp500_connessione`) ripristina le notifiche cloud. Segnalato da un utente che l'ha provata con un secondo client.

## Installazione

### Con HACS (consigliata)
1. In HACS cerca **Elkron MP500**.
2. Apri l'integrazione, **Scarica**, poi **riavvia Home Assistant**.

Se non la trovi nell'elenco (per esempio subito dopo la pubblicazione, che può richiedere fino a 8 ore), aggiungila come repository personalizzato:
1. HACS → menu a tre puntini → **Repository personalizzati**.
2. Incolla questo indirizzo nel campo "Repository":
   ```
   https://github.com/stefanodr/ha-elkron-mp500
   ```
   Categoria **Integrazione** → **Aggiungi**.
3. Cerca **Elkron MP500**, scarica, **riavvia Home Assistant**.

### Manuale
1. Copia la cartella `custom_components/elkron_mp500` in `/config/custom_components/` (sovrascrivendo la vecchia versione, se c'è).
2. **Riavvia Home Assistant.**

## Configurazione, passo per passo

1. **Impostazioni → Dispositivi e servizi → Aggiungi integrazione → Elkron MP500.**
2. Compila:

| Campo | Cosa mettere |
|---|---|
| Indirizzo IP IT500WEB | L'IP del modulo (lo stesso che apri nel browser per il Web Server). |
| Porta TCP | Quella predefinita (lasciala se non l'hai cambiata). |
| Intervallo di polling | Ogni quanti secondi leggere lo stato. Predefinito 10 s, minimo 1, massimo 300. |
| Utente / Password Web Server | **Facoltativi.** Sono lo stesso utente e la stessa password con cui entri nella pagina web del modulo. Servono **una sola volta** per leggere i nomi e **non vengono salvati**. Lasciali vuoti per avere "Ingresso N". |
| Codice impianto | **Facoltativo.** 8 cifre. Lascia il valore di fabbrica (precompilato) se non l'hai cambiato. |
| Codice tecnico | **Facoltativo.** Lascia il valore di fabbrica (precompilato) se non l'hai cambiato. |

3. Conferma. Se i codici non sono accettati dalla centrale vedrai l'errore "Codice impianto o codice tecnico non accettati".

### Cambiare nomi, tipi, intervallo (opzioni)
**Impostazioni → Dispositivi e servizi → Elkron MP500 → Configura:**
- **Nome ingresso N**: il nome che preferisci (ha la precedenza su quello della centrale).
- **Tipo ingresso N**: *Apertura* (generico), *Porta*, *Finestra* o *Movimento*. Decide come si legge lo stato: Aperto/Chiuso oppure Rilevato/Non rilevato, e l'icona.
- **Rileggi i nomi dalla centrale**: spunta e inserisci utente e password del Web Server. I nomi scritti a mano vengono sostituiti da quelli della centrale.

### Se hai cambiato i codici di fabbrica
Il *codice impianto* e il *codice tecnico* sono quelli impostati sulla centrale (li usa anche Hi-Connect per collegarsi). Se la configurazione li rifiuta, controlla di averli scritti giusti. Per cambiarli dopo la configurazione, elimina la voce e aggiungila di nuovo.

## Come funziona la convivenza con app, Web Server e Hi-Connect

La centrale accetta **un solo accesso web alla volta**, e ogni login viene scritto nel suo storico; in prove lunghe, centinaia di login al giorno hanno portato il Web Server della centrale a non rispondere più (serve staccare la corrente). Per questo l'integrazione:
- fa **un solo login e lo tiene aperto**, come Hi-Connect, leggendo lo stato ogni 10 secondi (predefinito) sulla stessa connessione; inserimento e disinserimento usano la stessa sessione;
- prima di entrare controlla se qualcuno è già collegato e, in quel caso, non prova nemmeno a fare login;
- offre l'interruttore **`switch.elkron_mp500_connessione`**: per usare la **pagina web o l'app Android** spegnilo (l'integrazione esce dal login e le entità risultano non disponibili); riprende da sola dopo 15 minuti, oppure quando lo riaccendi. Il servizio `elkron_mp500.pause` permette di scegliere i minuti (utile nelle automazioni). Per usare Hi-Connect fai lo stesso;
- se la lettura fallisce, mostra l'ultimo stato valido per 90 secondi, poi le entità diventano non disponibili;
- fa un login web anche per leggere i nomi, dura meno di un secondo e viene chiuso subito.

L'interruttore ha gli attributi **`login_totali`** e **`contatore_dal`**: i login fatti dall'integrazione dall'ultima volta che hai azzerato il contatore. Dopo aver riavviato la centrale chiama il servizio `elkron_mp500.reset_login_counter`: così si vede quanti login la centrale regge. L'interruttore ha anche `sessioni_web` (sessioni web previste, il cui login non è contato come extra). L'entità `Sistema` ha `sessioni_aperte` (sessioni dall'avvio di Home Assistant); con la sessione tenuta aperta deve restare basso.

## Entità create
Gli `entity_id` sono fissi e non cambiano se rinomini gli ingressi: `alarm_control_panel.elkron_mp500_sistema` e `binary_sensor.elkron_mp500_ingresso_1`, `..._2`, ... Usali nelle dashboard e nelle automazioni.


- `binary_sensor.*ingresso_N*`: acceso (aperto/rilevato) = bit `02` del valore, spento = chiuso. Attributi: `raw_state` (valore grezzo), `allarme` (questo ingresso ha fatto scattare l'allarme), `settori`.
- `alarm_control_panel.*sistema*`: `disarmed`, `armed_away`, **`triggered`** (allarme in corso: inserito e almeno un ingresso segnalato dalla centrale); con altri valori (per esempio solo alcuni settori inseriti dall'app) mostra **armed_custom_bypass** e l'attributo `stato_grezzo`. Attributi `sessioni_aperte`, `ingressi_in_allarme`.
- `switch.elkron_mp500_connessione`: acceso = integrazione collegata; spento = in pausa per pagina web/app. Attributi `login_totali`, `avvii` (avvii dell'integrazione) e `login_extra`.
- `sensor.elkron_mp500_login_extra` (diagnostico): login oltre quello di ogni avvio; deve restare vicino a zero.
- `binary_sensor.elkron_mp500_memoria_allarme`: acceso finché la centrale ricorda un allarme (attributo `ingressi`).
- `binary_sensor.elkron_mp500_manomissione` e `binary_sensor.elkron_mp500_guasto` (solo se nelle opzioni è impostato *Accesso ai settori*; il codice utente non serve): accesi finché la centrale elenca una manomissione o un guasto. Attributi: `voci` (dispositivo, numero, nome, descrizione e orologio della centrale di ogni voce), `letto_alle`, `ultimo_errore`. Le liste arrivano dal Web Server, che non può funzionare insieme al login dell'integrazione, quindi non vengono lette di continuo: si leggono una volta dopo l'avvio, quando gli ingressi cambiano in modo che può indicare un allarme o una manomissione (al massimo ogni 5 minuti) e con il servizio `elkron_mp500.read_panel_lists`. Un guasto che non tocca gli ingressi compare solo alla lettura successiva: chiama il servizio da un'automazione a orari fissi (per esempio ogni ora). Ogni lettura mette da parte l'integrazione per qualche secondo (un login in più). Le voci vengono dalle liste del Web Server e non sono ancora verificate su ogni centrale.
- `event.elkron_mp500_allarme`: genera `alarm_triggered` quando l'allarme parte e `alarm_stopped` quando finisce (attributo `ingressi`); un evento non si perde mai, nemmeno con un allarme breve.
- Se la centrale non risponde da più di 5 minuti (e l'interruttore di connessione è acceso) compare una voce in **Riparazioni**.

## Programmazione settimanale
Sostituisce il programmatore orario della centrale. Integrazione → Configura → *Programmazione settimanale*: aggiungi fasce con azione (inserisci / disinserisci), orario, giorni, nome facoltativo. L'inserimento viene saltato (con una notifica che indica l'ingresso) se un ingresso è aperto, a meno che la fascia non lo consenta. Le fasce di disinserimento richiedono **Consenti il disinserimento senza codice alle automazioni** nelle *Impostazioni* (il tastierino e `alarm_disarm` continuano a chiedere il codice). `switch.elkron_mp500_programmazione` sospende tutta la programmazione (vacanze); ogni esecuzione genera l'evento `elkron_mp500_schedule_run`. Spegni il programmatore della centrale. **Programmi:** le fasce appartengono a programmi ("Normale", "Vacanza"…); ogni programma ha il suo interruttore `switch.elkron_mp500_programma_<nome>` e girano solo i programmi accesi. Una vista pronta per la plancia è in `dashboards/programmazione.yaml`. Dopo una fascia di inserimento l'integrazione controlla i settori e ti avvisa se ne manca uno; le ultime esecuzioni restano nell'attributo `storico` di `switch.elkron_mp500_programmazione`.  Le fasce sono salvate in Home Assistant, le esecuzioni perse a Home Assistant spento non vengono recuperate. **Settori:** lasciali vuoti per tutto l'impianto, oppure scegline alcuni (per esempio solo il 7 in vacanza) per inserire/disinserire solo quelli, tramite il Web Server come fa la pagina web. Serve *Accesso ai settori* nelle opzioni (utente e password del Web Server e il tuo codice utente a 6 cifre; la password è salvata come hash, il codice come digitato, entrambi solo nel tuo Home Assistant). I servizi `elkron_mp500.arm_sectors` / `disarm_sectors` (`sectors: [7]`) fanno lo stesso dalle automazioni. Ogni comando sui settori libera per qualche secondo la connessione alla centrale, poi si ricollega.

## Blueprint di avviso
Due automazioni pronte in `blueprints/automation/elkron_mp500/`:

- **Avviso intrusione** (`intrusion_alert.yaml`): parte quando scatta l'allarme. Ogni *box* è un normale elenco di azioni, quindi puoi avvisare quante persone e dispositivi vuoi: fino a quattro box push (uno per persona o gruppo, es. `notify.mobile_app_...`), notifica persistente in Home Assistant, box vocali per altoparlanti Google/Nest (`tts.speak`), Alexa (`notify.alexa_media`) e satelliti Assist (`assist_satellite.announce`), più un box extra per telecamere, luci, script. Variabili disponibili in ogni box: `{{ titolo }}`, `{{ messaggio }}`, `{{ ingressi }}` (nomi degli ingressi che hanno fatto scattare l'allarme), `{{ ora }}`.
- **Connessione persa** (`connection_lost.yaml`): ti avvisa quando la centrale non risponde da N minuti; tace se l'interruttore di connessione è spento.

HACS installa solo la cartella dell'integrazione e non può installare i blueprint, quindi importali una volta con questi pulsanti:

- Avviso intrusione: [![Open your Home Assistant instance and show the blueprint import dialog.](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https://github.com/stefanodr/ha-elkron-mp500/blob/main/blueprints/automation/elkron_mp500/intrusion_alert.yaml)
- Connessione persa: [![Open your Home Assistant instance and show the blueprint import dialog.](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https://github.com/stefanodr/ha-elkron-mp500/blob/main/blueprints/automation/elkron_mp500/connection_lost.yaml)

Oppure a mano: Impostazioni → Automazioni → Blueprint → Importa blueprint, incolla l'URL GitHub del file (oppure copia i file in `config/blueprints/automation/elkron_mp500/`).

## Inserimento e disinserimento

Si usa il comando TCP di inserimento/disinserimento totale della centrale. **Inserimento e disinserimento totali sono verificati su una centrale MP500/8 reale** (versione 1.4.5). Dopo ogni comando l'integrazione rilegge lo stato per circa 10 secondi: se non cambia, restituisce un errore invece di far finta che sia andato a buon fine. La centrale non sempre manda una risposta di conferma al comando: per questo la prova che ha funzionato è lo stato letto subito dopo. Il comando di rete non chiede il codice utente: per evitare disinserimenti involontari imposta il **codice di disinserimento** di Home Assistant (sezione sotto) e **proteggi l'entità `Sistema`** (utenti Home Assistant, automazioni e dashboard) come proteggeresti il tastierino.

## Limiti noti

- Provata solo su **MP500/8 con IT500WEB** (firmware `it500web 2.0.170615`): lettura degli ingressi, stato, inserimento e disinserimento totali sono verificati su questo impianto. Altri modelli, firmware o impianti non sono verificati.
- **Codice impianto diverso da quello di fabbrica:** il codice impianto è inviato anche nel frame TCP di apertura sessione. Con il valore di fabbrica il frame è identico a quello catturato; con altri valori segue lo stesso formato ma **non è stato verificato** su una centrale reale. Se non funziona, apri una segnalazione.
- **Inserimento totale** = frame verificato con tutti i settori (maschera `ff 00`). Impianti con più di 8 settori potrebbero comportarsi diversamente.
- Valori di ingresso diversi da `00` e `02` (per esempio ingresso escluso, manomissione, allarme) non sono noti: guarda `raw_state` e segnalali.
- Nelle prove sul mio impianto due ingressi (una porta doppia e un EIR wireless) non hanno mostrato variazioni di stato nei byte letti: la corrispondenza fra alcuni sensori wireless e ingressi potrebbe non essere diretta.
- La centrale accetta un solo accesso web alla volta: per pagina web, app Android o Hi-Connect spegni prima l'interruttore `Connessione centrale` (riprende da solo dopo 15 minuti).
- Il protocollo non è documentato: un aggiornamento firmware del modulo può cambiarlo.

## Sicurezza

- Utente e password del Web Server **non vengono salvati**.
- Codice impianto e codice tecnico sono salvati nella configurazione di Home Assistant (servono a ogni riconnessione). I codici di fabbrica sono noti: cambiali sulla centrale se possibile.
- Non incollare mai password o codici in segnalazioni, log o catture di rete pubbliche.

## Risoluzione dei problemi

| Sintomo | Cosa controllare |
|---|---|
| "Connessione rifiutata" | IP e porta; il servizio TCP del modulo; riprova dopo qualche secondo. |
| "Impossibile comunicare" | Rete, IP, firewall; Web Server occupato da un altro client. |
| "Codice impianto o codice tecnico non accettati" | Codici scritti giusti? Li hai cambiati sulla centrale? |
| "Utente o password del Web Server non validi" | Stesse credenziali della pagina web del modulo. |
| Sensori sempre "non disponibili" | Log di Home Assistant (`custom_components.elkron_mp500`); `sessioni_aperte`. |
| Pagina web / app non entrano ("autenticazione fallita") | Spegni `switch.elkron_mp500_connessione`: la centrale tiene un solo accesso web alla volta. |
| Dopo una chiusura brutale di Home Assistant (container terminato, mancanza di corrente) l'integrazione aspetta e riprova | La centrale tiene la vecchia sessione web per circa 2 minuti (`maxidle` 120). Dalla 1.9.0 l'integrazione la chiude al prossimo avvio con il cookie che aveva salvato; se non ci riesce riprova da sola (10, 20, 40, 80 s): non serve fare nulla. Uno stop o un riavvio normale chiude la sessione correttamente. |
| Inserimento: "Stato dopo il comando non confermato" | La centrale non ha cambiato stato (es. ingressi aperti che bloccano l'inserimento): controlla sulla centrale. |

Per il log dettagliato aggiungi in `configuration.yaml`:
```yaml
logger:
  logs:
    custom_components.elkron_mp500: debug
```

## Segnalare un problema o contribuire

Apri una segnalazione indicando: modello e versione firmware (campo `cmodel` e `backend` della pagina `/sys/info.cgi` del modulo), versione di Home Assistant, il log (senza password né codici). Le catture di rete (Wireshark) sono molto utili ma **contengono credenziali**: oscurale prima di condividerle.

## Sviluppo e test

I test usano una centrale simulata e non hanno bisogno di hardware:
```
python -I tests/test_fake_panel.py      # protocollo (usa le porte di rete della centrale, in locale)
python - < tests/test_ha_parts.py       # lato Home Assistant (serve il pacchetto homeassistant)
```
Vedi `CHANGELOG.md` per la storia delle versioni. Licenza MIT.
