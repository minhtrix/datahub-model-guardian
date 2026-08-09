# DataHub Model Guardian

**Hackathon-Einreichung: Build with DataHub (Track 3/1)**

## Problem
Ein Data Engineer ändert ein Tabellen-Schema. Am Ende der Lineage-Kette hängt ein ML-Modell. Es bricht unbemerkt. DataHub weiß das (Lineage + ML-Metadaten) — aber niemand blockiert die Änderung.

## Lösung
Ein Guard, der schädliche Änderungen BLOCKIERT statt sie zu melden. 
1. **DETECT**: Schema-Änderung an einem Dataset erkennen.
2. **TRACE**: DataHub-Lineage bis zu den abhängigen ML-Modellen verfolgen.
3. **ASSESS**: Invarianten deterministisch prüfen (fehlt eine Spalte? Typwechsel?).
4. **BLOCK**: Bei kritischen Fehlern die Änderung ablehnen, in DataHub als deprecated/assertion markieren und Impact-Analyse liefern.
5. **GATE**: Human-in-the-Loop Freigabe (UI via Stitch) mit Append-Only Audit Logging in DataHub.

## Architektur
- **Keine LLM-Entscheidungen**: Guards sind Code, keine Prompts.
- **Append-Only Protokolle**: Wer, wann, was, warum — wird nach DataHub zurückgeschrieben.
- **Klartext**: Jede Blockade liefert einen verständlichen Report.

## Setup
*(Wird nach Tag 1 ergänzt)*
