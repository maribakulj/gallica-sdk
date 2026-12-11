# 0008 — Stockage du corpus : arborescence lisible, journal et index, sans blobs ni migration

Statut : accepté.

## Contexte

La feuille de route (chantier F) prévoyait :

- F3 : des blobs adressés par contenu (`blobs/sha256/…`), un index SQLite en mode WAL et une arborescence lisible matérialisée à la demande ;
- F8 : des exports RO-Crate, BagIt, et Parquet ou CSV ;
- F9 : une commande `gallica corpus migrate` qui marque les anciens artefacts `UNVERIFIABLE (legacy)` avant de les revalider.

Les tranches F1 à F8 ont été faites sur le stockage existant : une arborescence `documents/<ark>/…`, le journal `artifacts.jsonl` en ajout seul, et un index SQLite qui n'est qu'un cache du journal. Ce stockage tient déjà les objectifs mesurés : un million d'artefacts repris sans réseau en moins de 3 minutes et moins de 50 Mo de mémoire sur un runner GitHub, et 500 interruptions tirées au hasard sans état incohérent.

## Décision

- **Pas de blobs adressés par contenu.** L'arborescence lisible reste le stockage lui-même. L'intégrité est déjà garantie par le SHA-256 de chaque fichier dans le journal, vérifié à la reprise, à l'export et par `Corpus.status(verify=True)`. Une couche de blobs n'apporterait que la déduplication, sans objet ici : deux artefacts distincts de Gallica sont rarement identiques. Elle doublerait aussi les chemins à auditer. C'est le principe « aucune abstraction sans deux implémentations ».
- **L'index reste un cache**, reconstruit depuis le journal, en `synchronous=OFF`, sans WAL. Le journal, synchronisé ligne par ligne, est la seule référence.
- **Exports : BagIt + RO-Crate et CSV, pas de Parquet.** Le CSV se lit partout, sans dépendance. Parquet imposerait `pyarrow` (dépendance lourde et compilée) pour une table de quelques colonnes. Il se dérive du CSV en une ligne de `pandas` ou de `polars` pour qui en a besoin.
- **Pas de commande de migration.** Le format du journal ne change que par ajout de champs facultatifs (`run_id`, `version`). Un journal écrit avant 0.9 se lit tel quel. À la reprise, chaque fichier ancien est revalidé par les validateurs courants (F4) et redemandé s'ils le refusent. Son statut temporel est `unknown` tant qu'aucune exécution n'a relu sa notice (F5). C'est exactement ce que demandait F9, sans commande à part.

## Conséquences

- Le répertoire d'un corpus reste lisible et utilisable sans le SDK : des fichiers à leur place, un journal JSON, une table CSV.
- Un changement de contrat d'artefact (`_ARTIFACT_CONTRACT_VERSION`) change les empreintes : les artefacts concernés sont alors redemandés, pas convertis.

## Ce qui ferait revoir la décision

Des corpus où la même image ou le même texte reviennent massivement (déduplication utile) ; une demande d'export Parquet sans transformation possible côté utilisateur ; un changement incompatible du format du journal.

## Mise à jour (11 décembre 2026)

Le temps de reprise d'un million d'artefacts donné plus haut ne comptait pas la relecture des réponses d'origine, vérifiées depuis : il est de 198 à 899 s sur les runners GitHub selon le disque, toujours avec moins de 50 Mo de mémoire. La décision ne change pas.
