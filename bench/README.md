# Banc documentaire (chantier A3)

Une soixantaine de documents publics de Gallica, répartis selon les strates de la feuille de route (`strata.json`) : monographies avec et sans OCR, presse, manuscrits, images, musique et audiovisuel, droits, structure, cas limites. Pour chacun, le banc consigne l'**issue** de chaque artefact (`ok`, `empty` ou le type d'erreur) et son **statut d'identité**.

| Fichier | Contenu |
|---|---|
| `strata.json` | les strates, avec une requête CQL du SRU public ou des ARK choisis à la main ; une strate sans l'un ni l'autre porte une indication pour qui la complétera |
| `documents.csv` | les documents tirés (`select`), avec la requête d'origine ; versionné |
| `oracle.json` | les issues attendues : une observation relue (`"reviewed": true` une fois relue par une personne qui connaît les collections) |

Le script `scripts/document_bench.py` et le workflow `banc` (à la main, ou chaque mois) font les trois étapes depuis GitHub Actions, sur le réseau public :

1. `select` tire les documents de chaque strate du SRU (les 50 premières réponses, filtrées par la règle `pick` sur la qualité d'OCR) ;
2. `observe` demande, par le SDK et à son espacement par défaut, la notice, la pagination, la table des matières, le manifeste IIIF, puis le texte, l'ALTO et le `info.json` de la première vue et de la vue du milieu ; il vérifie aussi que le manifeste a autant de canevas que la pagination de vues, et que `info.json` donne les dimensions de la pagination ;
3. `check` compare l'observation à l'oracle et calcule les deux taux du § 6 : part des issues conformes, part des artefacts reçus porteurs d'un signal `verified` (le texte brut n'en porte aucun et n'est pas compté).

Tant que l'oracle n'est pas relu, le banc détecte des **changements**, pas des erreurs : une issue qui change d'un mois sur l'autre est à examiner, pas forcément à corriger.

Les strates « fascicule avec OLR », « plusieurs fascicules le même jour », « accès anonyme refusé (403) », « vues de reliure », « plus de 1 000 vues », « ARK redirigé (303) », « ressource retirée (410) » et « vidéo » demandent un choix à la main : le SRU ne permet pas de les tirer.

**Sélection versionnée (10 décembre 2026)** : 46 documents dans 18 strates, tirés après la correction ci-dessous ; les 9 strates vides demandent un choix à la main (voir plus haut et les indications de `strata.json`).

**Première sélection (9 décembre 2026).** 37 documents dans 15 strates. Elle a révélé deux défauts du SDK, corrigés depuis : une page SRU contenant des fascicules de presse (qui citent la liste des numéros de leur titre, `cb…/date`, comme seul identifiant Gallica) ou des notices de partenaires (dont l'`uri` est un identifiant OAI de leur entrepôt) était refusée en entier. La strate « partenaire » vise désormais des documents de partenaires hébergés dans Gallica, que le banc peut observer par leur ARK. « OCR partiel » reste à compléter à la main : parmi les 50 premiers résultats, `nqamoyen` vaut 0 ou plus de 90.
