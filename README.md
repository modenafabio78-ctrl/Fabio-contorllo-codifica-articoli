# Controllo Codifica Articoli SAP — Deduplicazione Multi-Azienda (100% Locale)

Software web **100% locale e privato** per individuare ed eliminare i doppioni di articoli tra più aziende/stabilimenti SAP, progettato per anagrafiche industriali con focus su **raccorderia Clamp / Tri-Clamp, DIN (11851/11850) e GAS (BSP/NPT)**, guarnizioni, valvole, serbatoi e pompe.

Nessun dato aziendale esce mai dal tuo PC o dalla tua rete locale: l'interfaccia web non usa CDN esterni e l'integrazione IA funziona esclusivamente con **modelli locali (Ollama / LM Studio / LAN privata)**.

---

## Funzionalità principali

1. **Caricamento multi-azienda a coppie di file Excel SAP**
   - **File 1 — Anagrafica Materiali (MM60, es. `Cartel1.xlsx`)**: chiave primaria `Materiale`, con `Descr. materiale`, `Divisione`, `Gruppo merci`, `Unità misura base`, `Prezzo`, `Autore`, ecc.
   - **File 2 — Record Info Acquisti (ME1M, es. `Cartel_2.xlsx`)**: collegato 1:N su `Materiale`, con `Fornitore`, `Fornitore/divisione fornitrice`, `Codice mat. fornitore`, prezzi ordine e storico documenti.
   - Gestione automatica degli articoli presenti solo nei Record Info Acquisti (recupero descrizione da `Materiale/gruppo merci`).
2. **Priorità configurabile dei prefissi aziendali**
   - Ordine predefinito: **`A.` → `11` → `I` → `W`** (completamente estendibile e riordinabile dall'interfaccia).
   - Quando un cluster di doppioni coinvolge più aziende, viene eletto automaticamente il **Codice Master** con priorità più alta, con possibilità di override manuale.
3. **Motore di rilevamento cloni a 3 livelli**
   - **Livello 1 — Certezza Matematica (100%)**: corrispondenza esatta di **`Fornitore` + `Codice mat. fornitore`** (normalizzati). Non scatta se il fornitore è diverso.
   - **Livello 2 — Motore Tecnico/Semantico Locale per Categoria**:
     - Classificazione automatica in categorie (`Raccorderia CLAMP`, `Raccorderia DIN`, `Raccorderia GAS`, `Guarnizioni`, `Valvole`, `Serbatoi`, `Pompe`, ecc.) e filtro per categoria o `Gruppo merci` SAP.
     - Espansione di abbreviazioni umane e sinonimi tecnici (dizionario editabile in `config/domain_dictionary.json` e dalla UI), conversione pollici ↔ DN (`1/2"`=DN15, `1"`=DN25, `1"1/2`=DN40, `2"`=DN50, `LT`=`L`=`LITRI`).
     - **Protezione anti-falsi positivi**: rileva e penalizza conflitti su parametri critici (`8 LT ≠ 5 LT`, `DN25 ≠ DN40`, `CLAMP ≠ DIN ≠ GAS`, `AISI 304 ≠ AISI 316L`, `EPDM ≠ PTFE`, `90° ≠ 45°`, `M/M ≠ F/F ≠ M/F`).
   - **Livello 3 — IA Locale (Ollama / LM Studio)**:
     - Verifica semantica fine su abbreviazioni umane, sinonimi e unità di misura con spiegazione in italiano.
     - **Blocco Privacy attivo di default**: rifiuta automaticamente qualsiasi URL non locale (`localhost` / LAN privata RFC1918).
4. **Revisione interattiva, Tabella Unificata (Step 4) & Export Excel (`.xlsx`)**
   - Revisione cluster per cluster (Approva, Rifiuta, Cambia Master, Escludi articolo, Chiedi verifica IA Locale).
   - **Tabella Unificata (`Tabella_Unificata`, primo foglio Excel + anteprima Step 4)**: ordinata per priorità (`A. → 11 → I → W`), con **Tabella Excel nativa a filtri multipli**, semaforo visivo (**Verde** = nessun clone, **Arancio** = possibile clone, **Rosso** = clone sicuro) e **cloni allineati nelle colonne subito a destra** sulla stessa riga del Master.
   - Fogli aggiuntivi inclusi nel file `.xlsx`:
     - `Riepilogo`
     - `Anagrafica_Pulita` (articoli unici mantenuti)
     - `Mappatura_Doppioni` (transcodifica `Codice Eliminato → Codice Master Mantenuto`)
     - `Record_Info_Unificati` (record info acquisti rimappati sul Master)
     - `Da_Verificare` (eventuali cluster ancora in sospeso)

---

## Avvio rapido sul tuo PC

### Windows — Versione 100% Portable (Consigliata — Zero Installazioni!)
1. Apri la sezione **Releases** di questo repository su GitHub e scarica **`Controllo-Codifica-Articoli-Windows-Portable.zip`** (tag `portable-latest`).
2. Estrai la cartella sul tuo PC o su una chiavetta USB (include già **Python Embeddable ufficiale** firmato da Python.org e tutte le librerie).
3. Fai doppio clic su **`AVVIA_PORTABLE.bat`** — si apre automaticamente il browser su `http://127.0.0.1:8000` senza installare nulla né richiedere diritti di amministratore.

### Windows / Linux / macOS (da sorgente con Python già installato)
- **Windows**: doppio clic su `avvia.bat`
- **Linux / macOS**: `chmod +x avvia.sh && ./avvia.sh` (oppure `pip install -r requirements.txt && python3 run.py`)

---

## Configurazione IA Locale 100% Portable (Opzionale, 100% Privata)

Nella scheda **2. Motore & IA Locale**, clicca **★ Wizard IA Locale Portable**:
1. **Passo 1**: il Wizard analizza automaticamente RAM, CPU ed eventuale GPU del tuo PC e ti consiglia il modello giusto (`Qwen 2.5 1.5B` / `3B` / `7B`).
2. **Passo 2**: puoi scegliere tra:
   - **Download automatico 100% Portable (1 clic)**: scarica `llama-server.exe` + modello `.gguf` nella cartella locale `ai_locale/`.
   - **Offline da chiavetta USB**: importa un file `.gguf` o `.zip` scaricato da un altro PC.
   - **Usa Ollama già installato**: rilevamento automatico su `localhost:11434`.
3. **Passo 3**: accende e spegne l'IA locale automaticamente su `127.0.0.1:1234` ed esegue un test guidato su una coppia di raccorderia Clamp (`DN50` vs `2"`).

---

## Test automatici
```bash
pytest -v
```
