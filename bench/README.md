# Banc documentaire (chantier A3)

Une soixantaine de documents publics de Gallica, répartis selon les strates de la feuille de route (`strata.json`) : monographies avec et sans OCR, presse, manuscrits, images, musique et audiovisuel, droits, structure, cas limites. Pour chacun, le banc consigne l'**issue** de chaque artefact (`ok`, `empty` ou le type d'erreur) et son **statut d'identité**.

| Fichier | Contenu |
|---|---|
| `strata.json` | les strates, avec une requête CQL du SRU public ou des ARK choisis à la main ; une strate sans l'un ni l'autre porte une indication pour qui la complétera |
| `documents.csv` | les documents tirés (`select`), avec la requête d'origine ; versionné |
| `explained.json` | les contrôles croisés qui ne tiennent pas pour une raison connue, avec cette raison |
| `oracle.json` | les issues attendues : une observation relue (`"reviewed": true` une fois relue par une personne qui connaît les collections) |

Le script `scripts/document_bench.py` et le workflow `banc` (à la main, ou chaque mois) travaillent depuis GitHub Actions, sur le réseau public :

1. `select` tire les documents de chaque strate **au hasard parmi tous les résultats** de la requête, sans regroupement, avec une graine ; la colonne `drawn` de `documents.csv` garde la graine, le rang tiré et le nombre de résultats. Les premiers résultats du SRU ne seraient qu'un échantillon de son classement ;
2. `observe` demande, par le SDK et à son espacement par défaut, la notice, la pagination, la table des matières, le manifeste IIIF, puis le texte, l'ALTO et le `info.json` de trois vues (la première, celle du milieu, une au hasard), et fait les contrôles croisés ci-dessous ;
3. `propose` transforme l'observation en oracle à relire. Un artefact tombé sur un incident passager (`transient` : 429, 502, 503, 504, coupure) n'y entre pas : une panne n'est pas une issue attendue ;
4. `check` compare l'observation à l'oracle et calcule la part des issues conformes, les statuts d'identité et la part des contrôles croisés qui tiennent. Un incident passager est `undecided`, pas une différence.

## Contrôles croisés

Comparer le SDK à sa propre observation ne prouve pas qu'il a raison. Ces contrôles comparent des services qui ne se connaissent pas, et n'ont pas besoin d'oracle :

| Contrôle | Ce qu'il oppose |
|---|---|
| nombre de pages lues = nombre de `<ordre>` dans la réponse | l'analyseur du SDK et les octets reçus |
| canevas du manifeste = vues de la pagination | IIIF Presentation et Pagination |
| dimensions de `info.json` = celles de la pagination | IIIF Image et Pagination |
| ALTO servi si et seulement si `hasContent` | ALTO et Pagination |
| proportions de la page ALTO = proportions de l'image | ALTO et IIIF Image |
| 95 % des mots en commun entre l'ALTO et le texte brut (à partir de 20 mots) | les deux services d'OCR |

Un contrôle qui ne tient pas désigne un défaut du SDK **ou** une incohérence du service : il est listé dans `cross_checks_failed`, et à examiner dans les deux cas. Une fois la cause établie du côté du service, elle est écrite dans `explained.json`.

**Première exécution du tirage au hasard (10 décembre 2026)** : 326 contrôles sur 336 tenaient. Les dix autres venaient de trois causes : deux documents dont l'ALTO écrit son numéro avec des zéros (`alto.081426`), refusés à tort par le SDK (corrigé) ; un document dont la pagination annonce `hasContent=false` alors que son OCR est servi (le SDK ne s'y fie plus seul) ; un fascicule dont l'ALTO d'une vue est refusé (403), ce qui ne dit rien de l'existence de l'OCR : le contrôle ne s'applique plus à un refus. Un document où un incident est survenu est désormais observé une seconde fois en fin de passage : 30 `info.json` avaient répondu 502, et la plupart répondaient quelques minutes plus tard.

**Second passage, le même jour** : 370 contrôles sur 373 tiennent, les trois autres sont expliqués ; toutes les notices, paginations, manifestes et `info.json` obtenus nomment leur document (`verified`). `oracle.json` vient de ce passage. Il n'est **pas relu** : il détecte des changements (il signale, par exemple, les six ALTO que le premier passage refusait à tort), il ne dit pas encore que chaque issue est juste. Huit `info.json` répondaient encore 502 et n'y figurent pas.

## Ce que le banc ne dit pas

Tant que l'oracle n'est pas relu, la comparaison détecte des **changements**, pas des erreurs. Et le banc est un jeu de cas, pas un sondage : deux ou trois documents par strate ne permettent d'estimer aucune proportion dans Gallica.

## Sélection

Les strates « fascicule avec OLR », « plusieurs fascicules le même jour », « accès anonyme refusé (403) », « vues de reliure », « plus de 1 000 vues », « ARK redirigé (303) », « ressource retirée (410) » et « vidéo » demandent un choix à la main : le SRU ne permet pas de les tirer.

**Sélection versionnée (10 décembre 2026)** : 48 documents dans 19 strates, tirés au hasard (graine 20261210) ; les strates vides demandent un choix à la main (voir plus haut et les indications de `strata.json`). La strate « partenaire » demande `provenance adj "bnf.fr"` : sans ce critère, presque tous les résultats sont des documents hébergés ailleurs.

**Première sélection (9 décembre 2026).** 37 documents dans 15 strates. Elle a révélé deux défauts du SDK, corrigés depuis : une page SRU contenant des fascicules de presse (qui citent la liste des numéros de leur titre, `cb…/date`, comme seul identifiant Gallica) ou des notices de partenaires (dont l'`uri` est un identifiant OAI de leur entrepôt) était refusée en entier. La strate « partenaire » vise désormais des documents de partenaires hébergés dans Gallica, que le banc peut observer par leur ARK. « OCR partiel » reste à compléter à la main : parmi les 50 premiers résultats, `nqamoyen` vaut 0 ou plus de 90.
