# 0002 — Espacement dérivé des quotas publiés, 90 % par défaut

Statut : accepté.

## Contexte

Les quotas des API Gallica sont publiés par opération et par minute sur [api.bnf.fr](https://api.bnf.fr/fr/conditions-dutilisation-et-quotas-des-api-gallica), avec un quota global et un volume d'images IIIF par minute. Dépasser un quota bloque l'adresse IP ; plusieurs processus d'une même machine partagent la même adresse.

## Décision

- Les quotas publiés sont recopiés une fois, avec leur source et leur date, dans `gallica.quotas` ; les intervalles par défaut en sont **dérivés** (`intervals_for`), jamais saisis à la main.
- Le SDK vise 90 % de chaque quota (`share=0.9`) : la marge absorbe les écarts d'horloge et les requêtes retentées, sans réduire le débit d'un tiers comme une marge de 80 % ou moins.
- Une pause demandée par la passerelle (429 avec `Retry-After`) s'applique à tous les clients du même limiteur, et n'est jamais raccourcie.

## Conséquences

- Un changement de quotas publiés se fait en un seul endroit ; un test compare la politique à la table recopiée.
- Les limites ne sont pas mesurées depuis un réseau privilégié : les mesures de validation tournent depuis GitHub Actions (workflow `mesures`), sur le réseau public.
- Plusieurs processus doivent partager un limiteur pour rester sous le quota d'une même adresse IP (voir quotas.md).

## Ce qui ferait revoir la décision

Une nouvelle table de quotas publiée, ou des mesures publiques montrant que 90 % provoque des blocages.

## Mise à jour (11 décembre 2026)

Le test compare désormais la table au texte de la page publique, conservé dans les tests ; le workflow `live` relit cette page chaque semaine.
