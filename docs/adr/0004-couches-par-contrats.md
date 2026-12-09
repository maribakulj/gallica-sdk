# 0004 — Couches imposées par contrats plutôt que réorganisation en sous-paquets

Statut : accepté. Écart motivé au § 3 de la feuille de route.

## Contexte

La feuille de route proposait une arborescence en sous-paquets (`http/`, `services/`, `provenance/`, `corpus/`, `ops/`). L'objectif était double : que les couches pures (formats, identité, modèles) ne dépendent pas du réseau, et que les adresses des services ne soient écrites qu'une fois. La même feuille de route fixe une règle contre la sur-ingénierie : aucune abstraction sans deux implémentations.

## Décision

Les modules existants restent en place ; les règles sont imposées par des contrats `import-linter` vérifiés en CI (voir architecture.md, « Couches ») et par un test qui refuse toute adresse de la passerelle hors de `routes.py` (`PATHS`, `permalink`).

## Conséquences

- Les objectifs du § 3 sont tenus et vérifiés mécaniquement, sans rompre les chemins d'import des utilisateurs ni déplacer du code sans gain.
- `client.py` reste le plus gros module. Le découper ne se justifiera qu'avec une seconde implémentation, par exemple un client asynchrone (B7).

## Ce qui ferait revoir la décision

L'arrivée d'un client asynchrone ou d'un second backend de stockage du corpus : les sous-paquets auraient alors deux implémentations à séparer.
