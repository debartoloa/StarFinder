# Procedura di Calibrazione Digitale a 1 Stella (Offset Sync)

Quando monti l'unità ottica **StarFinder** sulla slitta cercatore del telescopio, l'asse ottico della camera **OV5647** non è mai perfettamente parallelo all'asse ottico dell'oculare del telescopio. La funzione **Allinea (1-Stella)** compensa digitalmente questo disallineamento meccanico in pochi secondi.

---

## Perché Serve

- Un errore meccanico anche di soli `1.5°` tra cercatore/camera e telescopio farebbe uscire l'oggetto dal campo di un oculare ad alto ingrandimento (es. `15mm` o `10mm`).
- Con la calibrazione a 1 stella, la PWA misura la differenza angolare `(ΔAz, ΔAlt)` tra dove sta puntando il plate solver della camera e le coordinate reali della stella centrata nell'oculare, applicando automaticamente tale correzione a tutte le letture successive.

---

## Procedura Passo-Passo sul Campo

1. **Imposta Posizione e Ora:**
   - Apri la scheda **Camera & Setup** nella PWA.
   - Premi **Acquisisci GPS** (oppure inserisci manualmente Latitudine e Longitudine del sito osservativo).
   - Assicurati che il plate solver stia risolvendo il cielo (`LIVE` con stelle > 6).

2. **Scegli una Stella Brillante di Allineamento:**
   - Vai nella scheda **Catalogo** e filtra per **Stelle** (es. *Vega*, *Sirio*, *Arturo*, *Polare*, *Betelgeuse*, *Altair*).
   - Scegli una stella ben visibile e sopra l'orizzonte (`Alt > 15°`).

3. **Centra la Stella nell'Oculare del Telescopio:**
   - Muovi manualmente il telescopio fino a vedere la stella esattamente al centro dell'oculare (usa prima un oculare a lungo campo es. `25mm`, poi affina con uno più corto es. `15mm`).

4. **Esegui l'Allineamento:**
   - Nella schermata **Push-To**, premi il pulsante **Allinea (1-Stella)**.
   - La PWA calcola istantaneamente `ΔAz` e `ΔAlt` tra la posizione reale della stella selezionata e la posizione letta dal plate solver, salvando l'offset in `localStorage`.

5. **Punta gli Oggetti Deep-Sky:**
   - Seleziona qualsiasi oggetto Messier, NGC o pianeta dal **Catalogo**.
   - Segui le frecce direzionali fino al centro del reticolo (`< 0.5°`): l'oggetto apparirà direttamente nel campo dell'oculare!

> [!TIP]
> Se ruoti o smonti l'unità camera dalla slitta durante la serata, premi **Reset Offset** e ripeti la procedura su una stella brillante in meno di 15 secondi.
