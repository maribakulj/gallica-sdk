# 0003 — La réponse reçue d'abord ; identité contrôlée, jamais supposée

Statut : accepté.

## Contexte

Un travail scientifique doit pouvoir prouver ce qu'il a reçu, de quel service, à quelle date, et que la réponse concerne bien la ressource demandée. Les services peuvent servir une page d'erreur avec un statut 200, une réponse d'une autre vue, ou un contenu dont l'encodage déclaré est faux.

## Décision

- Les réponses sont validées avant d'être typées : un contenu qui n'est pas ce que le service annonce lève une erreur typée (`GallicaResponseError`), jamais un objet vide.
- Le contenu reçu est conservé (`raw_xml`, `raw_json`, `raw`, octets exacts pour la pagination et les corpus) ; une correction, comme celle de l'encodage déclaré de l'ALTO, porte sur la déclaration et jamais sur le contenu.
- Chaque réponse qui le permet est comparée à la ressource demandée (`IdentityStatus` : `verified`, `unverifiable`, `contradicted`). Une contradiction lève `GallicaIdentityError` ; en mode strict, une réponse invérifiable aussi.

## Conséquences

- Un défaut connu des services devient une exception documentée plutôt qu'une donnée fausse silencieuse (banc adversarial, `tests/adversarial`).
- Les signaux d'identité utilisés sont décrits dans identite.md, avec ceux qui ne le sont **pas** (par exemple `PHYSICAL_IMG_NR`).

## Ce qui ferait revoir la décision

Un service qui changerait de format sans préavis : la validation refuserait les réponses, ce qui est voulu ; le SDK serait corrigé, pas assoupli.

## Mise à jour (11 décembre 2026)

Un quatrième statut existe, `partial` : la réponse confirme une partie de ce qui a été demandé (par exemple la vue, mais pas le document). Voir [identite.md](../identite.md).
