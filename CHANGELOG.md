# Changelog

## 1.9.0
**English**
- The master switch of the schedule (`switch.elkron_mp500_programmazione`) is now called "Programmazione generale" instead of "Programmazione oraria", which was misleading. The entity id does not change.
- **Login counter.** The login that follows a planned web session (sector command, tamper/fault read, re-read of names) is no longer counted as "extra": `login_extra` now points only at real problems. New attribute `sessioni_web` (planned web sessions since the counter was reset) on the connection switch and on the `login_extra` sensor.
- **Reload without the wait.** After a logout the integration lets the module settle for 3 seconds before it logs in again, so changing the options (which reloads the integration) no longer ends in an HTTP 404 and a one-minute wait.
- **Hard kill of Home Assistant.** The session cookie is kept in a small file while the connection is open and cleared at a clean logout. If Home Assistant was killed, the next start logs that old session out first, instead of waiting for the panel to drop it (about 2 minutes). The failed "return to normal mode" at logout was already harmless (logged at debug level only).

**Italiano**
- L'interruttore generale della programmazione (`switch.elkron_mp500_programmazione`) ora si chiama "Programmazione generale" invece di "Programmazione oraria", che era fuorviante. L'entity id non cambia.
- **Contatore dei login.** Il login che segue una sessione web prevista (comando sui settori, lettura di manomissioni e guasti, rilettura dei nomi) non è più contato come "extra": `login_extra` indica solo problemi veri. Nuovo attributo `sessioni_web` (sessioni web previste dal reset del contatore) sull'interruttore di connessione e sul sensore `login_extra`.
- **Ricaricamento senza attesa.** Dopo un logout l'integrazione lascia 3 secondi al modulo prima di riaccedere, così cambiare le opzioni (che ricarica l'integrazione) non finisce più con un HTTP 404 e un minuto di attesa.
- **Chiusura brutale di Home Assistant.** Il cookie di sessione viene salvato in un piccolo file mentre la connessione è aperta e cancellato al logout normale. Se Home Assistant è stato terminato di colpo, al prossimo avvio la vecchia sessione viene chiusa subito, invece di aspettare che la centrale la lasci cadere (circa 2 minuti). L'errore al ritorno in modalità normale durante il logout era già innocuo (solo un messaggio di debug).

## 1.8.1
**English**
- **Schedule as a table.** The program switches have a new attribute `dettaglio` (time, action, weekdays, sectors, name, on/off of every slot). New card `dashboards/programmazione-tabella.yaml`: one table per program with a column for each weekday (L M M G V S D), the program switches on top, the armed sectors and the next run. Slots are still edited from Configure → Weekly schedule (a dashboard card cannot edit them).
- **Tamper and fault sensors.** New `binary_sensor.elkron_mp500_manomissione` and `binary_sensor.elkron_mp500_guasto` with the list of entries (device, number, name, description, panel clock) in the attribute `voci`. They need *Sectors access* in the options (no user code). The lists are read from the Web Server once after start, when the inputs change in a way that can mean an alarm or a tamper (at most every 5 minutes) and with the new service `elkron_mp500.read_panel_lists` (use it in an automation at fixed times to catch a fault that leaves the inputs untouched). Each read steps the integration aside for a few seconds. The entries have not been checked on every panel yet.
- README: after a hard kill of Home Assistant the panel keeps the old web session for about 2 minutes; the integration retries by itself.

**Italiano**
- **Programmazione a tabella.** Gli interruttori dei programmi hanno il nuovo attributo `dettaglio` (ora, azione, giorni, settori, nome, attiva/disattiva di ogni fascia). Nuova scheda `dashboards/programmazione-tabella.yaml`: una tabella per programma con una colonna per ogni giorno (L M M G V S D), gli interruttori dei programmi in alto, i settori inseriti e la prossima esecuzione. Le fasce si modificano ancora da Configura → Programmazione settimanale (una scheda della plancia non può modificarle).
- **Sensori di manomissione e guasto.** Nuovi `binary_sensor.elkron_mp500_manomissione` e `binary_sensor.elkron_mp500_guasto` con l'elenco delle voci (dispositivo, numero, nome, descrizione, orologio della centrale) nell'attributo `voci`. Richiedono *Accesso ai settori* nelle opzioni (il codice utente non serve). Le liste si leggono dal Web Server una volta dopo l'avvio, quando gli ingressi cambiano in modo che può indicare un allarme o una manomissione (al massimo ogni 5 minuti) e con il nuovo servizio `elkron_mp500.read_panel_lists` (usalo in un'automazione a orari fissi per vedere un guasto che non tocca gli ingressi). Ogni lettura mette da parte l'integrazione per qualche secondo. Le voci non sono ancora verificate su ogni centrale.
- README: dopo una chiusura brutale di Home Assistant la centrale tiene la vecchia sessione web per circa 2 minuti; l'integrazione riprova da sola.

## 1.8.0
**English**
- **Weekly schedule built into the integration**, replacing the panel's time programmer. Open the integration → Configure → *Weekly schedule*: add as many slots as you like, each with action (arm / disarm), time, weekdays, an optional name and an on/off flag. Arming slots skip an input that is open and tell you which one (persistent notification), unless the slot says to arm anyway; a slot does nothing if the alarm is already in the wanted state. Turn the panel's own programmer off so the two do not overlap.
- **Programs.** Slots belong to a program ("Normale", "Vacanza", as many as you want, up to 12). Each program has its own switch `switch.elkron_mp500_programma_<name>`; only the programs that are on run, so you can keep four or more and switch on just the ones you need (for example "Vacanza": disarm sector 7 at 08:00 and arm it at 21:00, the rest stays armed). Add, rename and delete programs from Configure → Weekly schedule; your existing slots go to "Normale". Programs can be switched from the dashboard: see `dashboards/programmazione.yaml`, a ready-made view with the program switches, the slots and next runs, the eight sector sensors and the last runs.
- **Check after arming.** About 10 seconds after an arming slot the integration checks that every sector it should have armed is armed; if not it notifies you with the missing sectors and fires `armed_incomplete`.
- **Run history kept across restarts**: the master switch has the attribute `storico` (last runs with the result), also shown in the view; a run that was refused (for example because the no-code disarm option is off) can no longer be lost with a restart.
- **Master switch** `switch.elkron_mp500_programmazione` (off = schedule paused, e.g. on holiday). Its attributes show the slots, the next run and the last run. Every run fires the event `elkron_mp500_schedule_run` (`result`: `done`, `skipped_already`, `skipped_open_input`, `skipped_schedule_off`, `skipped_program_off`, `armed_incomplete`, `refused_disarm_not_allowed`, `failed`) so you can send your own notifications.
- **Disarming without a code, for the schedule and automations.** New option "Allow disarming without a code from automations" (off by default). Needed for disarming slots, and enables the service `elkron_mp500.scheduled_disarm`. The dashboard keypad, `alarm_control_panel.alarm_disarm` and voice assistants keep asking for the code.
- Notes: slots are saved in Home Assistant storage (editing them does not reload the integration, so no extra login on the panel); a run missed because Home Assistant was off is not made up.
- **Single sectors.** A slot can now act on chosen sectors (for example only sector 7, the armored door with the EIR, while on holiday), and two new services `elkron_mp500.arm_sectors` / `disarm_sectors` (`sectors: [7]`) do the same from automations. The TCP channel only knows "everything", so sectors go through the Web Server, exactly like the web page (login, user code, activate/deactivate; seen in a browser capture). New options page **Sectors access**: Web Server user, password and your 6-digit user code. The password is stored only as the hash the web page itself sends; the code is stored as typed (the panel needs it in clear). Both stay in your Home Assistant and are checked when you save (nothing is changed on the panel). Each sector command lets go of the integration's panel connection for a few seconds, then reconnects (one extra login each). The entities keep their last state meanwhile. Sectors already in the wanted state (according to the polled panel state) are left alone, with no login at all; arming a sector looks only at the open inputs of that sector. `disarm_sectors` asks for the disarm code like a normal disarm; scheduled slots need the no-code option. The module must be back in idle mode before the web commands are accepted: the integration waits for it (a few seconds, without sending anything) and logs the wait. **Eight new sensors `binary_sensor.elkron_mp500_settore_1` … `_8`** show which sectors are armed, read for free from the panel state the integration already polls (first byte = bit mask, sector n = bit n-1: all armed `ff 00`, all but sector 7 `bf 00`; checked on sector 7 so far). The alarm entity lists them in `settori_inseriti` and shows "partially armed" when only some are armed; `settori_inseriti_ultimo_noto` is the last list read from the Web Server, to compare.
- **Alarm with partial arming (fix).** When only some sectors were armed (for example the vacation scenario, or sector 2 alone) the alarm was never detected: the entity stayed "partially armed", `ingressi_in_allarme` stayed empty and the `alarm_triggered` event never fired. Any armed sector now counts, and the entity goes to `triggered`. Memory left over from before is still ignored when more sectors get armed. Found by a user (alarm raised by accident while arming one sector).
- **Cloud notifications warning.** While the integration is connected the panel sends nothing to the Elkron cloud (e-mail/app), real alarms included. Now stated in the README and in the setup form; use the `alarm_triggered` event or the blueprint.
- **Isolated inputs.** Input sensors have the attribute `isolato` (bit 0x10: input isolated from the panel's technician menu), also when the input is open (0x12).
- **Re-reading names no longer disturbs the panel.** The option "Re-read names" now steps aside like the sector commands (keeps the last state, waits for the panel to release the web login), instead of reconnecting at once and getting a refused login. The log now says why the connection was paused.

**Italiano**
- **Programmazione settimanale integrata**, al posto del programmatore orario della centrale. Apri l'integrazione → Configura → *Programmazione settimanale*: aggiungi quante fasce vuoi, ognuna con azione (inserisci / disinserisci), orario, giorni, nome facoltativo e interruttore attiva/disattiva. Le fasce di inserimento non inseriscono se un ingresso è aperto e dicono quale (notifica persistente), a meno che la fascia non indichi di inserire comunque; una fascia non fa nulla se l'allarme è già nello stato voluto. Spegni il programmatore della centrale perché i due non si sovrappongano.
- **Programmi.** Le fasce appartengono a un programma ("Normale", "Vacanza", quanti ne vuoi, fino a 12). Ogni programma ha il suo interruttore `switch.elkron_mp500_programma_<nome>`; girano solo i programmi accesi, quindi puoi averne quattro o più e tenere accesi solo quelli che ti servono (per esempio "Vacanza": disinserisci il settore 7 alle 08:00 e reinseriscilo alle 21:00, il resto resta inserito). Aggiungi, rinomina ed elimina i programmi da Configura → Programmazione settimanale; le fasce già create vanno in "Normale". I programmi si accendono e spengono dalla plancia: vedi `dashboards/programmazione.yaml`, una vista pronta con gli interruttori dei programmi, le fasce e le prossime esecuzioni, gli otto sensori dei settori e le ultime esecuzioni.
- **Controllo dopo l'inserimento.** Circa 10 secondi dopo una fascia di inserimento l'integrazione controlla che tutti i settori che doveva inserire lo siano; se no ti avvisa con i settori mancanti e genera `armed_incomplete`.
- **Storico delle esecuzioni conservato ai riavvii**: l'interruttore generale ha l'attributo `storico` (ultime esecuzioni con l'esito), mostrato anche nella vista; un'esecuzione rifiutata (per esempio perché manca l'opzione del disinserimento senza codice) non si perde più con un riavvio.
- **Interruttore generale** `switch.elkron_mp500_programmazione` (spento = programmazione sospesa, per esempio in vacanza). Gli attributi mostrano le fasce, la prossima e l'ultima esecuzione. Ogni esecuzione genera l'evento `elkron_mp500_schedule_run` (`result`: `done`, `skipped_already`, `skipped_open_input`, `skipped_schedule_off`, `skipped_program_off`, `armed_incomplete`, `refused_disarm_not_allowed`, `failed`) per mandare le tue notifiche.
- **Disinserimento senza codice, per la programmazione e le automazioni.** Nuova opzione "Consenti il disinserimento senza codice alle automazioni" (spenta di default). Serve alle fasce di disinserimento e abilita il servizio `elkron_mp500.scheduled_disarm`. Il tastierino della card, `alarm_control_panel.alarm_disarm` e gli assistenti vocali continuano a chiedere il codice.
- Note: le fasce sono salvate nello storage di Home Assistant (modificarle non ricarica l'integrazione, quindi nessun login in più sulla centrale); un'esecuzione persa perché Home Assistant era spento non viene recuperata.
- **Singoli settori.** Una fascia può agire su settori scelti (per esempio solo il 7, la porta blindata con l'EIR, quando sei in vacanza), e due nuovi servizi `elkron_mp500.arm_sectors` / `disarm_sectors` (`sectors: [7]`) fanno lo stesso dalle automazioni. Il canale TCP conosce solo "tutto", quindi i settori passano dal Web Server, come la pagina web (login, codice utente, attiva/disattiva; visto in una cattura del browser). Nuova pagina delle opzioni **Accesso ai settori**: utente e password del Web Server e il tuo codice utente a 6 cifre. La password è salvata solo come hash, quello che invia la pagina stessa; il codice come digitato (la centrale lo vuole in chiaro). Restano nel tuo Home Assistant e vengono verificati al salvataggio (sulla centrale non cambia nulla). Ogni comando sui settori libera per qualche secondo la connessione dell'integrazione alla centrale, poi si ricollega (un login in più ciascuno). Nel frattempo le entità mantengono l'ultimo stato. I settori già nello stato voluto (secondo lo stato della centrale già letto) non vengono toccati, senza alcun login; inserendo un settore si guardano solo gli ingressi aperti di quel settore. `disarm_sectors` chiede il codice di disinserimento come un disinserimento normale; le fasce programmate richiedono l'opzione senza codice. Il modulo deve essere tornato a riposo prima che i comandi web siano accettati: l'integrazione lo aspetta (qualche secondo, senza inviare nulla) e registra l'attesa nel log. **Otto nuovi sensori `binary_sensor.elkron_mp500_settore_1` … `_8`** mostrano quali settori sono inseriti, letti gratis dallo stato della centrale che l'integrazione già legge (primo byte = maschera di bit, settore n = bit n-1: tutto inserito `ff 00`, tutto tranne il settore 7 `bf 00`; verificato finora sul settore 7). L'entità allarme li elenca in `settori_inseriti` e mostra "parzialmente inserito" quando solo alcuni sono inseriti; `settori_inseriti_ultimo_noto` è l'ultimo elenco letto dal Web Server, per confronto.
- **Allarme con inserimento parziale (correzione).** Con solo alcuni settori inseriti (per esempio lo scenario vacanza, o il solo settore 2) l'allarme non veniva mai rilevato: l'entità restava "parzialmente inserito", `ingressi_in_allarme` vuoto e l'evento `alarm_triggered` non partiva. Ora conta qualsiasi settore inserito e l'entità passa a `triggered`. La memoria precedente continua a essere ignorata quando si inseriscono altri settori. Segnalato da un utente (allarme provocato per errore inserendo un solo settore).
- **Avviso sulle notifiche cloud.** Finché l'integrazione è connessa la centrale non invia nulla al cloud Elkron (e-mail/app), allarmi veri compresi. Ora è scritto nel README e nel modulo di configurazione; usa l'evento `alarm_triggered` o il blueprint.
- **Ingressi isolati.** I sensori degli ingressi hanno l'attributo `isolato` (bit 0x10: ingresso isolato dal menu tecnico della centrale), anche con l'ingresso aperto (0x12).
- **Rileggere i nomi non disturba più la centrale.** L'opzione "Rileggi i nomi" ora si mette da parte come i comandi sui settori (mantiene l'ultimo stato, aspetta che la centrale liberi il login web) invece di ricollegarsi subito e farsi rifiutare il login. Il log dice ora perché la connessione è in pausa.

## 1.7.3
**English**
- **Extra logins are now measured.** The integration counts how many times it has started (Home Assistant restarts and reloads, one login each) and shows the logins beyond those as `sensor.elkron_mp500_login_extra` (diagnostic). It should stay close to zero; a value that keeps growing means the session is being dropped and reopened. The connection switch has the new attributes `avvii` and `login_extra` next to `login_totali`.
- The counter saved by the previous version cannot tell restarts from other logins, so it starts again from zero once, on the first start after the update. `reset_login_counter` now resets both numbers.
- Limit: a setup that fails and is retried by Home Assistant counts as a new start, so `login_extra` can read slightly lower than the real value (never negative).

**Italiano**
- **I login in più ora si misurano.** L'integrazione conta quante volte è stata avviata (riavvii di Home Assistant e ricariche, un login ciascuno) e mostra i login oltre quelli come `sensor.elkron_mp500_login_extra` (diagnostico). Deve restare vicino a zero; un valore che continua a salire indica che la sessione cade e viene riaperta. L'interruttore di connessione ha i nuovi attributi `avvii` e `login_extra` accanto a `login_totali`.
- Il contatore salvato dalla versione precedente non distingue i riavvii dagli altri login, quindi riparte da zero una volta, al primo avvio dopo l'aggiornamento. `reset_login_counter` ora azzera entrambi i numeri.
- Limite: un avvio che fallisce e viene ritentato da Home Assistant conta come un nuovo avvio, quindi `login_extra` può risultare leggermente più basso del reale (mai negativo).

## 1.7.2
**English**
- **No login left open on restart.** If Home Assistant was restarted or the integration reloaded while it was connecting, the technical session stayed open on the panel and the next start waited about two minutes for it to expire (`sesstate 5`). The integration now always logs out, also when the setup is cancelled and when Home Assistant stops.
- **Re-reading names no longer fails with "username or password not valid".** The panel allows one web login at a time, so with the integration's own session open any other login was refused (and the attempt could break the running session). While the names are read the integration now leaves the panel for a few seconds and then reconnects.
- **TCP port refused right after the mode change** (`Errno 111`): the connection is now retried a few times (1 s apart) instead of failing the whole login.
- **Cookie handling (issue #1).** A `clogin.cgi` answered with 404, or with NAK when no cookie was sent, now gets one retry on a brand-new cookie (a cookie-less `GET /sys/info.cgi`). A NAK that carried a cookie (wrong codes) is never repeated. The debug log now shows which cookie names were sent and received (never their values), to help find the cause on modules where the first login is refused.
- Not changed: the alarm memory on firmware 01.10 (byte `0x09` instead of `0x04`); we need more data (see issue #1).

**Italiano**
- **Nessun login lasciato aperto al riavvio.** Se Home Assistant veniva riavviato o l'integrazione ricaricata mentre si connetteva, la sessione tecnica restava aperta sulla centrale e all'avvio successivo si aspettavano circa due minuti che scadesse (`sesstate 5`). Ora l'integrazione esce sempre dal login, anche quando l'avvio viene interrotto e quando Home Assistant si ferma.
- **La rilettura dei nomi non fallisce più con "utente o password non validi".** La centrale accetta un solo accesso web alla volta: con la sessione dell'integrazione aperta qualsiasi altro login veniva rifiutato (e il tentativo poteva rompere la sessione in corso). Durante la lettura dei nomi l'integrazione ora lascia la centrale per qualche secondo e poi si riconnette.
- **Porta TCP rifiutata subito dopo il cambio di modalità** (`Errno 111`): la connessione viene riprovata alcune volte (a distanza di 1 s) invece di far fallire tutto il login.
- **Gestione del cookie (issue #1).** Un `clogin.cgi` che risponde 404, o NAK quando non era stato inviato nessun cookie, ora riceve un nuovo tentativo con un cookie nuovo (un `GET /sys/info.cgi` senza cookie). Un NAK arrivato con un cookie (codici errati) non viene mai ripetuto. Il log di debug mostra quali cookie (solo i nomi, mai i valori) sono stati inviati e ricevuti, per trovare la causa sui moduli in cui il primo login viene rifiutato.
- Non modificata: la memoria allarme sul firmware 01.10 (byte `0x09` invece di `0x04`); servono più dati (vedi issue #1).

## 1.7.1
**English**
- **Panels with a non-default plant code.** Bytes 1-2 of every frame are the first two bytes of the plant code, not a constant `55 55`; all commands (start, keepalive, inputs, state, arm, disarm) are now addressed with the configured plant code. Until now they only worked with the factory code `55555555`. Reported by @giorgioparri (issue #1).
- **Escaped bytes.** Inside a frame the panel sends `0x03` as `11 03` and `0x11` as `11 11`. The reader now removes the escapes and reads up to the real end of the frame, so replies whose data (or address) contain those values are no longer rejected. Frames we send escape the address, plant code and checksum the same way.
- Tests cover a plant code containing `11` and `03` and a 25-input reply with those values as data. **Not yet tried on a real panel with a non-default plant code**: feedback welcome. Nothing changes for the factory code (the frames are identical to before).

**Italiano**
- **Centrali con codice impianto diverso da quello di fabbrica.** I byte 1-2 di ogni frame sono i primi due byte del codice impianto, non una costante `55 55`; tutti i comandi (avvio, keepalive, ingressi, stato, inserimento, disinserimento) ora sono indirizzati con il codice impianto configurato. Finora funzionavano solo con il codice di fabbrica `55555555`. Segnalato da @giorgioparri (issue #1).
- **Byte con escape.** Dentro un frame la centrale invia `0x03` come `11 03` e `0x11` come `11 11`. Il lettore ora toglie gli escape e legge fino alla vera fine del frame, quindi le risposte con questi valori nei dati (o nell'indirizzo) non vengono più rifiutate. I frame che inviamo applicano lo stesso escape a indirizzo, codice impianto e checksum.
- I test coprono un codice impianto con `11` e `03` e una risposta con 25 ingressi con quei valori nei dati. **Non ancora provato su una centrale reale con codice impianto diverso**: feedback benvenuto. Con il codice di fabbrica non cambia nulla (i frame sono identici a prima).

## 1.7.0
**English**
- **Real alarm detection.** The panel keeps saying "armed" while the siren sounds; the alarm shows only in the input bytes (bit `04`: `06` = open and in alarm, `04` = closed again but remembered). The alarm panel entity now reports **triggered** while an alarm is in progress, with the inputs in `ingressi_in_allarme`. Inputs left over in the panel's memory at the moment of arming are ignored until they clear, so an old alarm is not reported as new.
- Fixed: an input with value `06` (open and in alarm) showed as closed. The sensor now tests the "open" bit.
- New `event.elkron_mp500_allarme` (`alarm_triggered` / `alarm_stopped`) and `binary_sensor.elkron_mp500_memoria_allarme`; new `allarme` attribute on each input.
- A **Repairs** entry appears when the panel has not answered for more than 5 minutes (not while the connection switch is off).
- A stray `0x03` byte in the panel's reply (seen while the alarm was sounding) no longer closes the session.
- Two **blueprints** (`blueprints/automation/elkron_mp500/`): intrusion alert with separate boxes for several push users, persistent notification, Google/Nest, Alexa and Assist voice announcements and extra actions; and connection lost.

**Italiano**
- **Rilevamento vero dell'allarme.** La centrale continua a dire "inserita" mentre la sirena suona; l'allarme si vede solo nei byte degli ingressi (bit `04`: `06` = aperto e in allarme, `04` = richiuso ma ricordato). L'entità allarme ora mostra **triggered** durante un allarme, con gli ingressi in `ingressi_in_allarme`. Gli ingressi rimasti nella memoria della centrale al momento dell'inserimento vengono ignorati finché non si azzerano, così un vecchio allarme non è segnalato come nuovo.
- Corretto: un ingresso con valore `06` (aperto e in allarme) risultava chiuso. Ora il sensore controlla il bit "aperto".
- Nuovi `event.elkron_mp500_allarme` (`alarm_triggered` / `alarm_stopped`) e `binary_sensor.elkron_mp500_memoria_allarme`; nuovo attributo `allarme` su ogni ingresso.
- Compare una voce in **Riparazioni** quando la centrale non risponde da più di 5 minuti (non se l'interruttore di connessione è spento).
- Un byte `0x03` isolato nella risposta (visto durante l'allarme) non chiude più la sessione.
- Due **blueprint** (`blueprints/automation/elkron_mp500/`): avviso intrusione con box separati per più utenti push, notifica persistente, avvisi vocali Google/Nest, Alexa e Assist e azioni extra; e connessione persa.

## 1.6.1
- Se rinomini un'entità dall'interfaccia (per esempio un ingresso), il nome nuovo resta anche dopo un riavvio o una ricarica. Lo spostamento delle entità create dalle versioni precedenti sugli identificativi stabili ora avviene una sola volta, al passaggio a questa versione.
- Il controllo del codice di disinserimento (e il salvataggio di un codice nuovo nelle opzioni) non blocca più Home Assistant: l'operazione, volutamente lenta, è eseguita fuori dal ciclo principale.

## 1.6.0
- **Una sola sessione, tenuta aperta** (come Hi-Connect), invece di un login a ogni lettura: le versioni 1.5.6-1.5.8 aprivano centinaia di sessioni al giorno e la centrale alla fine smetteva di rispondere sul web. Intervallo di lettura di nuovo 10 s (minimo 1, massimo 300).
- **Interruttore `switch.elkron_mp500_connessione`.** La centrale accetta un solo accesso web alla volta: per usare pagina web o app Android spegni l'interruttore, l'integrazione esce dal login e resta ferma; riprende da sola dopo 15 minuti o quando lo riaccendi. Nella card di esempio la spia RETE è questo interruttore (verde = collegata, ambra = in pausa).
- Prima di fare il login l'integrazione controlla se qualcuno è già dentro (`sesstate`): in quel caso non prova ad entrare e non allunga le attese.
- Inserimento e disinserimento usano la sessione già aperta, senza un nuovo login.
- Se la lettura fallisce, l'ultimo stato valido resta per 90 secondi, poi le entità diventano non disponibili.
- Contatore dei login fatti dall'integrazione dall'ultima ripartenza della centrale (attributi `login_totali` e `contatore_dal` dell'interruttore), per capire il limite reale.

## 1.5.8 (prova)
- **Corretto un login lasciato aperto.** Se l'accesso riusciva ma un passo successivo veniva rifiutato (per esempio il cambio di modalità), l'integrazione chiudeva la connessione senza uscire dal login. La centrale lo teneva per circa due minuti e rifiutava gli accessi successivi, anche quelli dell'integrazione stessa, con attese sempre più lunghe. Ora esce sempre dal login.
- Le letture rimandate per l'attesa dopo un errore sono scritte nel registro di debug e non più tra gli avvisi.

## 1.5.7 (prova)
- Inserimento e disinserimento ignorano l'attesa dopo un errore e, se un altro accesso (pagina web, app, Hi-Connect) occupa la centrale, riprovano una volta dopo 5 secondi.
- Messaggio più chiaro quando la centrale rifiuta l'accesso: indica che può essere aperto un altro accesso.

## 1.5.6
- **Una sessione completa a ogni lettura.** La centrale accetta un solo accesso web alla volta e chiude la connessione TCP circa un minuto dopo l'uscita dal login, quindi tenerla aperta non funziona (log: chiusura ogni ~60 s). Ora ogni lettura fa login, legge, chiude TCP, torna in modalità normale ed esce come Hi-Connect. Tra una lettura e l'altra pagina web, app e Hi-Connect sono liberi.
- Intervallo di lettura: predefinito 60 s, minimo 30, massimo 600 (le configurazioni più veloci vengono portate a 30).
- Dopo un accesso fallito (per esempio mentre usi Hi-Connect) l'integrazione aspetta 1, 2, 4… fino a 15 minuti prima di riprovare.
- Registro: ogni lettura fallita è segnalata con il motivo.

## 1.5.5 (esperimento)
- Il login HTTP resta aperto (con refresh ogni 10 secondi) finché la connessione TCP è in uso, come fa Hi-Connect. Con il login rilasciato la centrale chiudeva la connessione TCP circa una volta al minuto. Svantaggio da verificare: la centrale accetta un solo accesso web alla volta, quindi pagina web e app potrebbero non entrare finché l'integrazione è collegata.

## 1.5.4 (prova)
- Dopo un accesso fallito a IT500WEB (per esempio errore 404) l'integrazione aspetta 1 minuto, poi 2, 4... fino a 15 minuti prima di riprovare, invece di ripetere il login a ogni lettura.
- Keepalive TCP lasciato come nella cattura di Hi-Connect (circa 8 al secondo): ogni 3 secondi la centrale chiudeva la connessione circa una volta al minuto.
- Ogni chiusura della sessione TCP per errore è ora registrata come avviso, con il motivo e il numero di sessioni aperte, per capire perché si riapre.

## 1.5.2
- Tastierino: il codice è controllato subito e il popup si chiude senza aspettare i secondi che la centrale impiega a eseguire il comando. Un codice errato è segnalato subito; se il comando poi fallisce compare una notifica persistente.

## 1.5.1
- Tastierino a schermo per la card: servizi `elkron_mp500.keypad_press` e `elkron_mp500.keypad_submit`. Le cifre restano solo in memoria (mai nello stato o nello storico), si azzerano dopo 30 secondi e il contatore è nell'attributo `cifre_digitate`. Non serve nessun helper.
- Card di esempio pronta in `examples/dashboard_card.yaml`.

## 1.5.0
- Codice di disinserimento facoltativo a 6 cifre, scelto dall'utente in Opzioni e gestito solo da Home Assistant (la centrale non lo conosce). Salvato solo come hash PBKDF2 con salt.
- Inserimento sempre senza codice. Senza codice impostato il comportamento è invariato.
- Blocco di 5 minuti dopo 5 codici errati consecutivi.

## 1.4.5 — l'evento dopo il comando non è più necessario
- **Corretto:** sulla centrale reale, dopo inserimento o disinserimento l'evento `0x12` non arrivava, e l'integrazione dopo 8 secondi dava `TimeoutError` anche se il comando era riuscito. Ora l'evento è facoltativo (si aspetta fino a 3 s): la prova che il comando ha funzionato è lo stato letto subito dopo, che viene controllato per circa 10 secondi.
- Un evento `0x12` che arriva in ritardo viene ignorato invece di far fallire la lettura successiva.
- Test: la centrale simulata ora prova tre casi: evento puntuale, evento assente, evento in ritardo.

## 1.4.4 — correzione dell'errore dopo inserimento e disinserimento
- **Corretto:** inserire o disinserire funzionava ma Home Assistant mostrava un errore (`TimeoutError`). Dopo il comando la centrale manda un `0x16` isolato (dopo circa 0,3 s) e la risposta vera, l'evento `0x12`, circa 0,2 s più tardi (visto nella cattura di Hi-Connect). L'integrazione scambiava il `0x16` per la risposta e smetteva di aspettare. Ora ignora i `0x16` isolati e attende la risposta vera.
- Il test con la centrale simulata ora riproduce questo comportamento reale (prima rispondeva subito).

## 1.4.3 — errori di inserimento/disinserimento leggibili
- Se inserire o disinserire genera un errore, Home Assistant mostra la causa reale ("Inserimento non riuscito: ...") invece di "unknown error", e il log riporta i dettagli. Lo stato viene riletto comunque.

## 1.4.2 — id delle entità fissi e prevedibili
- Gli `entity_id` non dipendono più dal nome: `alarm_control_panel.elkron_mp500_sistema` e `binary_sensor.elkron_mp500_ingresso_1` ... `_N`. Prima erano ricavati dal nome intero (per esempio `binary_sensor.ingresso_1_ingressi_princ_pt_e_1p`) e cambiavano se rinominavi un ingresso, rompendo dashboard e automazioni.
- All'avvio le entità create dalle versioni precedenti vengono rinominate una sola volta con gli id fissi (se l'id è libero). Gli id non verranno più cambiati.

## 1.4.1 — diagnostica del rifiuto di accesso
- Il messaggio "codici non accettati" compariva con qualsiasi rifiuto della centrale, anche se la causa era un altro accesso attivo (app, Web Server, Hi-Connect). Ora il messaggio dice di controllare i codici e, se sono giusti, di chiudere gli altri accessi e aspettare 2 minuti.
- Il log di Home Assistant riporta la risposta della centrale al rifiuto (non contiene codici).

## 1.4.0 — versione pubblicabile (GitHub / HACS)
- **Codici configurabili.** Codice impianto (`plantid`) e codice tecnico (`code`) sono campi facoltativi nella configurazione (valori di fabbrica precompilati). Prima erano scritti nel codice. Il codice impianto entra anche nel frame TCP di apertura sessione (verificato solo con il valore di fabbrica).
- **Nomi automatici o "Ingresso N".** Con le credenziali del Web Server i nomi si leggono dalla centrale; altrimenti, o per ingressi senza nome, "Ingresso 1, 2, 3...". Il numero di ingressi si rileva dalla centrale.
- **Utente e password del Web Server non vengono più salvati**: servono solo per leggere i nomi (configurazione e "Rileggi i nomi"). La migrazione toglie quelli già salvati.
- **Modello letto dalla centrale** (`cmodel`) e mostrato nel dispositivo.
- **Stato allarme:** valori diversi da "tutto inserito" / "tutto disinserito" non sono più mostrati come disinserito, ma come inserimento parziale (`armed_custom_bypass`), con `stato_grezzo`.
- **Icone:** il tipo generico "Apertura" mostra porta aperta/chiusa.
- Rimossi nomi e tipi specifici dell'impianto dell'autore (migrazione da 1.0/1.2) e `single_config_entry`: si possono configurare più centrali.
- Errori più chiari: codici non accettati, codice impianto o tecnico non valido.
- File per la pubblicazione: `hacs.json`, workflow GitHub (hassfest, HACS, test), `.gitignore`, README completo.

## 1.3.2 — login web con doppio MD5
- **Corretto:** la password del Web Server va inviata come **MD5 dell'MD5** della password (32 caratteri esadecimali). Verificato dall'utente confrontando l'hash della cattura con la propria password: `md5(md5(password))` corrisponde. La 1.3.1 inviava un solo MD5 e veniva rifiutata.
- Test aggiornati: il Web Server simulato accetta solo il doppio MD5.

## 1.3.1 — correzione del login web
- **Corretto:** il login al Web Server per leggere i nomi veniva rifiutato ("Utente o password non validi") anche con credenziali giuste. Il browser non invia la password in chiaro ma come stringa esadecimale di 32 caratteri (nella cattura: `pwd` di 32 caratteri minuscoli esadecimali). Ora l'integrazione invia l'**MD5** della password. È l'ipotesi più probabile per un hash a 32 caratteri; non ho potuto leggere il codice della pagina per confermarlo.
- La password resta salvata nella configurazione di Home Assistant come l'hai scritta.
- Test: il Web Server simulato accetta solo l'MD5 e il test verifica che la password non viaggi in chiaro.

## 1.3.0 — nomi e settori letti dalla centrale
- **Nomi dalla centrale.** Con utente e password del Web Server l'integrazione fa **un solo login breve** (meno di un secondo: login, `plantstructure.cgi`, logout) e legge i nomi di ingressi e settori. Il login avviene alla configurazione e quando spunti "Rileggi i nomi dalla centrale" nelle opzioni, non a ogni avvio. Il codice a 6 cifre non serve.
- **Settori.** Ogni sensore mostra nell'attributo `settori` i settori a cui appartiene (per esempio l'ingresso 9, EIR VERANDA, è nel settore 7).
- **Priorità dei nomi:** nome scritto a mano nelle opzioni, poi nome della centrale, poi `Ingresso N`. Quando rileggi i nomi dalla centrale, i nomi scritti a mano vengono sostituiti.
- **Credenziali facoltative.** Senza utente e password tutto funziona come nella 1.2.1.
- **Stati sempre via TCP.** Letture, inserimento e disinserimento non cambiano. La 1.3.0 non tiene una sessione web aperta: gli altri dispositivi (app, web, Hi-Connect) restano liberi.
- **Diagnostica.** L'entità `Sistema` ha l'attributo `sessioni_aperte`: quante sessioni HTTP+TCP sono state aperte dall'avvio. Deve restare vicino a 1: se cresce di continuo la connessione cade e ogni login viene scritto nello storico della centrale.
- Test: `fetch_structure` contro il Web Server simulato (nomi, settori, logout, password errata, 503) e il flusso di configurazione e opzioni.

### Da verificare sul tuo impianto
- Il login web una tantum con il tuo utente.
- Dopo qualche ora, `sessioni_aperte` e quanti login TECNICO compaiono nello storico.

## 1.2.1 — tipo di ingresso (Aperto/Chiuso invece di Acceso/Spento)
- **Corretto:** nella 1.2.0 i sensori non avevano una classe dispositivo e Home Assistant li mostrava come Acceso/Spento. Ora ogni ingresso ha un **tipo** (Apertura, Porta, Finestra, Movimento) impostabile dalle opzioni: porta, finestra e apertura danno Aperto/Chiuso, movimento dà Rilevato/Non rilevato. Il tipo predefinito è Apertura.
- **Migrazione.** Il primo avvio imposta il tipo dai nomi che avevi: ingresso 7 = Porta, ingresso 9 = Movimento (EIR). Gli altri restano Apertura e si cambiano dalle opzioni. Le scelte già fatte non vengono sovrascritte.
- Test aggiornati: migrazione 2 → 3 → 4, classe dispositivo e campi delle opzioni.

## 1.2.0 — sensori creati dalla lettura della centrale
- **Ingressi dinamici.** Le entità `binary_sensor` sono create in base ai byte della risposta `0x84` (oggi 9 sulla tua MP500/8), non più da una lista fissa. Se la centrale ne riporta di più o di meno, cambia il numero di sensori dopo il ricaricamento.
- **Nomi modificabili.** Nuove opzioni dell'integrazione (Impostazioni → Dispositivi e servizi → Elkron MP500 → Configura): un campo nome per ogni ingresso. Senza nome il sensore si chiama `Ingresso N`.
- **Aggiornamento senza sorprese.** Un'installazione esistente conserva i nomi di prima: alla migrazione (versione 3 della voce) vengono copiati nelle opzioni.
- **Polling da 1 s.** L'intervallo si imposta da 1 a 300 s, anche dalle opzioni. I sensori di movimento restano aperti solo ~3 s, quindi con 10 s molti scatti non si vedono.
- **Nessuna classe dispositivo.** Il tipo (porta, movimento, ...) non è noto dal traffico: si imposta per ogni entità dalle impostazioni di Home Assistant.
- Test: `tests/test_fake_panel.py` copre ora anche risposte con 4 e 12 ingressi e il rifiuto di un frame incoerente; `tests/test_ha_parts.py` controlla migrazione, entità e opzioni con Home Assistant 2026.2.3.

### Mappatura verificata dalle catture (15/10/2026)
- Ingresso 7 = porta blindata (byte 7 a `02` per ~23 s all'apertura).
- L'ingresso 1 ha dato due impulsi di ~3 s: i sensori non sono ancora associati a tenda ed EIR veranda.
- Gli ingressi 8 e 9 non si sono mai mossi.

### Non verificato
- Il significato dei valori diversi da `00` e `02`: potrebbero essere isolato, allarme o manomissione.
- Le due parti Home Assistant sono state provate senza una istanza reale in funzione.

## 1.1.0 — inserimento/disinserimento via TCP
- **Corretto:** `arm()` e `disarm()` ora inviano il comando TCP `0x11` e non chiamano più `/sys/mode.cgi`. Quell'endpoint cambia solo il `sysmode` del modulo IT500WEB (1 a riposo, 2/3 servizio TCP) e non comanda l'allarme.
- **Corretto:** i frame `CMD_ARM` e `CMD_DISARM` erano di 15 byte (mancava un `00`); ora sono i 16 byte della cattura Hi-Connect.
- La risposta attesa al comando è `0x12` (record evento), non `0x11`.
- Dopo il comando viene riletto lo stato generale (`0x80`) fino a 6 volte; se non cambia, l'azione fallisce con un errore invece di fingere di riuscire.
- Prima di ogni comando la sessione viene riaperta con la sequenza catturata (login HTTP, mode 2/3, avvio TCP).
- Un solo lock serializza letture e comandi, così il polling non si sovrappone a un inserimento.
- Aggiunto `tests/test_fake_panel.py`: centrale simulata (HTTP + TCP) basata sulla cattura.

### Non ancora verificato su impianto reale
- Il comando è stato provato solo contro la centrale simulata. Provalo prima con l'impianto in condizioni sicure (sirena scollegata o avvisa chi è in casa).
- La logica degli ingressi e dei sensori wireless non è cambiata.
- Il payload `ff 00` del comando sembra una maschera di settori, ma non è confermato.

## 1.0.0 — release finale
- Basata sulla 0.4.4 e collaudata dall'utente sulla propria centrale Elkron MP500/8 con IT500WEB: esito positivo riferito dall'utente.
- Conservati senza modifiche il client TCP, il bootstrap HTTP e la logica/comandi dell'entità `Sistema`.
- Campo IP senza indirizzo precompilato; porta TCP predefinita.
- Documentazione d'installazione e ripristino aggiornata.
- Il codice tecnico resta quello della base 0.4.4; non è esposto come opzione configurabile in questa release.

### Limiti noti
- Il collaudo hardware è quello dell'impianto dell'utente, non una certificazione per tutti i modelli/firmware.
- La sequenza HTTP ereditata dalla 0.4.4 include richieste `/sys/mode.cgi` che possono cambiare la modalità della centrale. È stata mantenuta per preservare il comportamento collaudato.
- I nomi degli ingressi sono personalizzati per l'impianto di riferimento e non sono recuperati dinamicamente.
