# 0001 — Accès anonyme seulement

Statut : accepté.

## Contexte

La passerelle d'API de la BnF (`openapi.bnf.fr`) sert les API Gallica sans authentification, avec des quotas par adresse IP publiés sur [api.bnf.fr](https://api.bnf.fr/fr/conditions-dutilisation-et-quotas-des-api-gallica). D'autres modes d'accès peuvent exister ou apparaître, avec d'autres quotas et d'autres obligations.

## Décision

La 1.0 ne connaît que l'accès anonyme : aucune clé, aucun jeton, aucun identifiant n'est envoyé ni stocké. La politique de quotas appliquée est celle de l'accès anonyme.

## Conséquences

- Pas de secret à protéger dans le SDK, ses journaux ou ses corpus (voir SECURITY.md).
- Un utilisateur qui disposerait d'un autre accès ne peut pas l'utiliser par le SDK sans le modifier.

## Ce qui ferait revoir la décision

La publication par la BnF d'un mode d'accès authentifié documenté, avec ses quotas.
