# Projektplan: primtech MCP-Server & AutoCAD-3D-Workflow

**Basis-Repository:** `codesknight/AutoCAD-MCP` (MIT-Lizenz, Fork / eigenes Repo)

**Sicherheitsmuster:** Dry-Run-Vorschau & AutoCAD-Undo-Gruppen (inspiriert von `LokmenoWer/best-cad-mcp`)

**Erstes End-to-End-Ziel:** Sauberes Git-/Dev-Setup + Testlauf, bei dem aus einem PDF und Anweisungen 3D-Geometrie nach zentralen Layer- und Farbregeln erzeugt wird

## Überblick der Phasen

| Phase | Titel | Kernergebnis | Verifikationskriterium | 
| ----- | ----- | ----- | ----- | 
| **Phase 1** | Git-Projekt & Dev-Umgebung | Fork/Repo mit MIT-Lizenz, Python-Umgebung, Basis-Ordnerstruktur | Basis-MCP-Tool erreicht laufendes AutoCAD fehlerfrei | 
| **Phase 2** | Zentrale Layer- & Farbregeln | `config/cad_standards.json` + `cad/standards.py` | Kategorien erzeugen/prüfen Layer & Farben deterministisch | 
| **Phase 3** | Dry-Run & Undo-Gruppen | `dry_run=True`-Default + Undo-Marken/Rollback | Dry-Run ändert nichts; echte Änderungen sind per Undo revidierbar | 
| **Phase 4** | PDF + Anweisungen → 3D-Geometrie | `tools/primtech_3d.py` + End-to-End-Test mit PDF & Prompts | 3D-Bauteile landen auf richtigen Layern mit korrekten Farben | 

## Phase 1: Sauberes Git-Projekt & Dev-Umgebung aufsetzen

### Ziele

* Eigenes Repository auf Basis von `codesknight/AutoCAD-MCP` anlegen und die MIT-Lizenz sowie Copyright-Hinweise sauber beibehalten.

* Reproduzierbare lokale Entwicklungsumgebung einrichten und die Verbindung zur laufenden AutoCAD-Instanz prüfen.

* Klare Ordnerstruktur für Konfiguration, CAD-Regeln/Sicherheit und 3D-/primtech-Tools schaffen.

### Geplante Struktur

```
├── config/
│   └── cad_standards.json
├── cad/
│   ├── standards.py
│   └── transaction_guard.py
├── tools/
│   └── primtech_3d.py
├── tests/
└── README_DEV.md

```

### Schritte & Verifikation

1. **Repository & Branches aufsetzen:** Fork/Klon anlegen, MIT-Lizenz prüfen und `develop` sowie Feature-Branches (`feat/cad-standards-config`, `feat/dry-run-undo`, `feat/pdf-3d-test`) anlegen.

   * *Verifikation:* `git status`, `git branch -a` und vorhandene `LICENSE`-Datei im Projektverzeichnis prüfen.

2. **Dev-Umgebung starten & COM-Verbindung testen:** Virtuelle Umgebung einrichten, Abhängigkeiten installieren und ein Basis-Tool (z. B. Layer abfragen) gegen eine geöffnete Testzeichnung ausführen.

   * *Verifikation:* Tool liefert die Layer der aktiven Zeichnung ohne COM- oder Threading-Fehler.

### GitHub-Copilot-Prompt (Phase 1)

```
Analysiere dieses Repository auf Basis von codesknight/AutoCAD-MCP.
1. Prüfe, ob die MIT-Lizenzdatei erhalten ist, und erstelle eine kurze README_DEV.md für die lokale Entwicklungsumgebung (Python venv/uv, Start des MCP-Servers, Verbindung zu AutoCAD).
2. Lege eine saubere Ordnerstruktur für unsere Erweiterungen an:
   - config/cad_standards.json (zentrale Layer-, Farb- und Bauteil-Zuordnungsregeln)
   - cad/standards.py (Laden, Validieren und Anwenden von Layer/Farbe/Undo/Dry-Run)
   - cad/transaction_guard.py (Dry-Run & Undo-Gruppen)
   - tools/primtech_3d.py (3D-Erstellungs- & Prüf-Tools)
3. Zeige mir die exakten Befehle zum Starten und Verifizieren der Verbindung zu AutoCAD. Ändere noch keine bestehende Kernlogik ohne Erklärung.

```

## Phase 2: Zentrale Layer-, Farb- & Bauteil-Regeln (Single Source of Truth)

### Ziele

* Zentrale, erweiterbare Verwaltung aller Bauteilkategorien in `config/cad_standards.json`.

* Automatische Zuordnung von Layer, AutoCAD-Farbe (ACI / RGB), Linientyp und Hilfslinien-/Referenzeigenschaften über `cad/standards.py`.

### Mindest-Kategorien für den Start

* `metal_parts` (*Metallteile*)

* `insulators` (*Isolatoren*)

* `foundations` (*Fundamente*)

* `support_structures` (*Support Structures*)

* `helper_lines` (*Hilfslinien*)

### Schritte & Verifikation

1. **`config/cad_standards.json` definieren:** Für jede Kategorie Ziel-Layer, Farbwert, Linientyp, Beschreibung und `is_helper`-Flag festlegen.

   * *Verifikation:* Konfigurationsvalidierung beim Start schlägt bei ungültigen/unbekannten Kategorien sauber fehl statt stillschweigend falsche Layer zu nutzen.

2. **`cad/standards.py` implementieren:** Funktionen zum Laden der Standards, Anlegen/Prüfen von Layern und Zuweisen der Eigenschaften an AutoCAD-Objekte bereitstellen.

   * *Verifikation:* Unit-Tests sowie ein Testaufruf in AutoCAD erzeugen/prüfen Layer und Farben für mehrere Kategorien korrekt.

### GitHub-Copilot-Prompt (Phase 2)

```
Implementiere in `config/cad_standards.json` und `cad/standards.py` eine zentrale Regelverwaltung für unsere 3D-Bauteile.
Berücksichtige mindestens diese Kategorien (erweiterbar):
- metal_parts (Metallteile)
- insulators (Isolatoren)
- foundations (Fundamente)
- support_structures (Support Structures)
- helper_lines (Hilfslinien)

Anforderungen:
- Jede Kategorie definiert: `layer_name`, `color_aci` (und optional `color_rgb`), `linetype`, `description` sowie `is_helper` (bool).
- `cad/standards.py` lädt die Konfiguration zentral, validiert sie beim Start und stellt Funktionen bereit wie:
  - `get_component_standard(category: str)`
  - `ensure_layer_for_category(doc, category: str)` (legt Layer an oder aktualisiert/prüft Farbe & Linientyp)
  - `apply_standard_to_entity(doc, entity, category: str)`
- Schreibe Unit-Tests für gültige und ungültige Kategorien.

```

## Phase 3: Sicherheitsmuster (Dry-Run-Vorschau & AutoCAD-Undo-Gruppen)

### Ziele

* Standardmäßig `dry_run=True` bei allen schreibenden 3D-/primtech-Operationen, damit vorab ein nachvollziehbarer Ausführungsplan entsteht.

* Kapselung realer Änderungen in AutoCAD-Undo-Gruppen inklusive sauberer Fehlerbehandlung und Rollback-Hinweis.

### Schritte & Verifikation

1. **Dry-Run-Plan implementieren:** Liefert geplante Bauteile, Ziel-Layer, Farben, Parameter und Validierungswarnungen, ohne AutoCAD zu verändern.

   * *Verifikation:* Bei `dry_run=True` entstehen keine neuen Objekte oder Layer-Änderungen in der Zeichnung.

2. **Undo-Gruppen & Fehlerpfad absichern:** Öffnet/schließt Undo-Marken rund um Schreibschritte und fängt Ausnahmen kontrolliert ab.

   * *Verifikation:* Nach einem Testlauf mit `dry_run=False` lässt sich die erzeugte Geometrie per Undo in AutoCAD sauber zurücknehmen.

### GitHub-Copilot-Prompt (Phase 3)

```
Baue in `cad/transaction_guard.py` ein Sicherheitsmuster für schreibende CAD-/primtech-Befehle ein, inspiriert von Dry-Run-Plänen und Undo-Gruppen aus `LokmenoWer/best-cad-mcp`:
1. `dry_run: bool = True` als Standard bei schreibenden Operationen: gibt einen strukturierten `plan` (geplante Bauteile, Layer, Farben, Parameter, Validierungswarnungen) zurück, ohne AutoCAD zu ändern.
2. Bei `dry_run=False`: kapselt die Ausführung im aktiven AutoCAD-Dokument in einer Undo-Gruppe (`StartUndoMark` / `EndUndoMark` bzw. passendem COM/Command-Mechanismus) und stellt sicher, dass bei Exceptions eine saubere Fehlermeldung mit Hinweis auf Undo/Rollback zurückgegeben wird.
3. Zeige, wie ein Tool diesen Guard nutzt, und schreibe Tests für den Dry-Run-Pfad.

```

## Phase 4: End-to-End-Test mit PDF + Anweisungen → 3D-Geometrie

### Ziele

* Test-Workflow aufbauen, bei dem aus einem PDF (z. B. Skizze, Datenblatt oder Spezifikation) und Text-Anweisungen eine strukturierte 3D-Bauteilliste abgeleitet und in AutoCAD erzeugt wird.

* Sicherstellen, dass alle erzeugten 3D-Elemente den Regeln aus `config/cad_standards.json` folgen.

### Schritte & Verifikation

1. **3D-Erstellungs-Tool in `tools/primtech_3d.py` implementieren:** Unterstützt Grundkörper/3D-Elemente (z. B. Quader/Box, Zylinder, Hilfslinien) mit Position, Maßen, Ausrichtung, Einheitencheck, Standard-Anwendung und Transaction-Guard.

   * *Verifikation:* Tool lässt sich im MCP-Server registrieren und im Dry-Run mit einer Test-Spezifikation prüfen.

2. **End-to-End-Test mit PDF + Anweisungen durchführen:** Ein Test-PDF plus Anweisungen (z. B. Fundament, Support Structure, Isolator, Hilfslinie) über den Client/Agenten verarbeiten, `dry_run=True` prüfen und anschließend `dry_run=False` ausführen.

   * *Verifikation:* Die 3D-Geometrie erscheint an den erwarteten Koordinaten auf den richtigen Layern und Farben in AutoCAD und lässt sich per Undo zurücksetzen.

### GitHub-Copilot-Prompt (Phase 4)

```
Erstelle in `tools/primtech_3d.py` ein Tool (z. B. `create_3d_components_from_spec`), das eine strukturierte Liste von 3D-Bauteilen entgegennimmt (z. B. aus einer PDF-Spezifikation und Nutzeranweisungen abgeleitet) und in der aktiven AutoCAD-Zeichnung 3D-Geometrie erzeugt.

Anforderungen:
- Unterstütze Grundkörper/3D-Elemente wie Quader/Box (`box`), Zylinder (`cylinder`), Linie/Hilfslinie (`line` / `helper`) mit Position, Abmessungen und Ausrichtung sowie Einheitencheck (z. B. mm/m).
- Nutze zwingend `cad/standards.py` für Layer-Erstellung und Farb-/Linientyp-Zuordnung anhand der Bauteilkategorie (`metal_parts`, `insulators`, `foundations`, `support_structures`, `helper_lines`).
- Nutze den Dry-Run- & Undo-Guard aus Phase 3 (`dry_run: bool = True` als Default).
- Ergänze außerdem eine kurze Anleitung/Hilfsfunktion, wie PDF-Inhalte (Text + Seitenbilder für den Chat/Agenten) als strukturierte Bauteil-Spezifikation an das Tool übergeben werden.

```

## Arbeitsregeln für die Zusammenarbeit mit GitHub Copilot

* **Immer eine Phase nach der anderen** umsetzen und vor dem Wechsel zur nächsten Phase in AutoCAD verifizieren.

* **Kleine Diffs anfordern:** Bei komplexen Schritten gezielt nach den betroffenen Dateien und den konkreten Testbefehlen fragen.

* **Änderungen an `config/cad_standards.json` versionieren:** Neue Bauteilklassen oder Farb-/Layer-Anpassungen direkt in der JSON-Datei pflegen statt Werte hart in Tool-Funktionen zu kodieren.