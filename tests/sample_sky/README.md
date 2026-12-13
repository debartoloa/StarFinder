# Dataset Immagini di Test del Cielo (`tests/sample_sky/`)

Questa cartella contiene immagini statiche del cielo (sintetiche di riferimento a **60° FOV** e scatti reali **PNG/JPG**) utilizzabili per testare offline il **Plate Solver** di StarFinder sia da riga di comando (`tests/test_plate_solve_images.py`) sia direttamente dalla **PWA** (*Setup → Camera & Plate Solver → Sorgente Immagine Test*).

---

## Come aggiungere nuovi frame di test

1. Copia nella cartella `tests/sample_sky/` le immagini del cielo in formato **`.png`**, **`.jpg`** o **`.jpeg`** (es. scatti reali della tua OV5647 4mm/Wide oppure frame di test da altre fotocamere/dataset).
2. *(Opzionale)* Aggiungi una voce in `metadata.json` specificando:
   - `filename`: nome esatto del file.
   - `label`: descrizione leggibile mostrata nella PWA.
   - `fov_deg`: campo visivo orizzontale reale dell'immagine in gradi (es. `60.0` per OV5647 Standard 4mm, `77.0` per OV5647 Wide, `10.2` per ottiche 25mm a campo stretto).
   - `expected_solved`: `true` (deve risolvere con il DB `fov60`), `false` (test negativo atteso non risolto), oppure `null` (informativo / dipende dal DB FOV caricato).

> **Nota sul FOV (Field of View):** il database stellare standard di StarFinder (`pi-server/data/starfinder_fov60.npz` e `starfinder_fov77.npz`) è ottimizzato per ottiche grandangolari **50°–88° FOV**. Le immagini a campo stretto (`~10° FOV`, come i frame 512×512 di ottiche 25mm) mostrano correttamente l'estrazione delle stelle e il ragionamento del solver nella scheda **Live**, ma richiedono un database generato per quel FOV specifico per ottenere un match astrometrico.

---

## Esecuzione Test CLI

```bash
python tests/test_plate_solve_images.py
```

Lo script scansiona automaticamente tutte le immagini in `tests/sample_sky/` e stampa per ciascuna: stelle rilevate, coordinate `RA / Dec` risolte, tempo di elaborazione in `ms` e stato `PASS / FAIL / INFO`.
