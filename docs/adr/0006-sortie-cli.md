# 0006 — Une enveloppe JSON par appel de la CLI

Statut : accepté.

## Contexte

La CLI sert surtout des scripts et des agents. Ils doivent distinguer sans analyser de texte une réussite, une erreur à réessayer, une erreur d'identité et un argument invalide, et savoir d'où vient chaque donnée.

## Décision

Chaque appel écrit un seul objet JSON : `{"ok": true, "command", "data", "identity", "provenance", "warnings"}` ou `{"ok": false, "error": {"type", "message", "retryable", "status", "reference", "not_before"}}`. Les codes de sortie sont fixés : 0 réussite, 1 erreur, 2 argument invalide, 3 erreur transitoire, 4 identité. Chaque commande correspond à une opération de `capabilities()`, et un test vérifie cette correspondance (voir cli.md).

## Conséquences

- Rupture avec la sortie de `1.0.0rc1`, signalée dans le CHANGELOG ; elle intervient avant la 1.0.
- Les réponses brutes ne sortent que sur demande (`--raw`), ce qui garde la sortie lisible et bornée.

## Mise à jour (11 décembre 2026)

Deux codes de sortie s'ajoutent : 5 (`corpus` terminé, mais des artefacts ont échoué) et 130 (interruption par Ctrl-C).
