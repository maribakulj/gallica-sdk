# 0005 — Dataclasses figées, sans pydantic

Statut : accepté.

## Contexte

Les résultats doivent être immuables, typés, sérialisables en JSON (CLI, agents, corpus) et légers à installer dans des environnements de recherche variés.

## Décision

Les modèles sont des `dataclass(frozen=True, slots=True)` ; les champs de type dictionnaire sont figés (`MappingProxyType`). La seule dépendance d'exécution est `httpx`. La sérialisation JSON est faite par le SDK (CLI : champ pour champ, réponses brutes sur demande).

## Conséquences

- Pas de validation déclarative : la validation est explicite, dans les lecteurs de formats et `parsing.py`, et testée par mutation.
- Pas de JSON Schema produit automatiquement à ce stade ; s'il le faut, il sera dérivé des dataclasses.

## Ce qui ferait revoir la décision

Un besoin de schémas publiés que la dérivation depuis les dataclasses ne couvrirait pas.

## Mise à jour (11 décembre 2026)

Le JSON Schema de la sortie de la CLI est maintenant dérivé des dataclasses (`gallica.schema`), comme prévu, sans dépendance.
