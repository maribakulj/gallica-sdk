# Recherche SRU

## Une page de résultats

```python
from gallica import Gallica

with Gallica() as gallica:
    results = gallica.search(
        'gallica all "Victor Hugo"',
        maximum_records=20,
    )

print(results.total)
print(results.arks)
```

`maximum_records` est limité à 50 afin de respecter le contrat SRU utilisé par le SDK.

## Affiner une recherche avec Categories

Le service `Categories` agrège une requête CQL et renvoie les valeurs utilisables pour affiner la recherche :

```python
with Gallica() as gallica:
    facets = gallica.categories('gallica all "Victor Hugo"')

for item in facets.for_category("language"):
    print(item.display_value, item.approximate_count, item.cql_field)
```

Un `CategoryValue` conserve quatre informations distinctes : le nom du critère Categories, la `clean_value` fournie pour l'affinage, le libellé d'affichage éventuel et `approximate_count`.

Le mot *approximate* est volontaire : la documentation BnF indique que `howMany` est une estimation du moteur et que le nombre de résultats après affinage peut différer. Le SDK ne transforme donc pas cette valeur en un faux total exact.

Le service retourne au plus 20 valeurs par critère. Certains critères comme `language`, `provenance`, `date` et `creator` peuvent donc être incomplets. Les catégories plus fermées comme `typedoc`, `free_access` et `nqamoyen` sont documentées comme exhaustives dans ce cadre.

Le nom du critère Categories n'est pas toujours le champ CQL correspondant. Le SDK expose uniquement les mappings explicitement documentés via `item.cql_field` et `CATEGORY_CQL_FIELDS`, par exemple :

```python
from gallica import CATEGORY_CQL_FIELDS

CATEGORY_CQL_FIELDS["language"]   # "dc.language"
CATEGORY_CQL_FIELDS["typedoc"]    # "dc.type"
CATEGORY_CQL_FIELDS["creator"]    # "dc.creator"
```

La documentation liste aussi une catégorie `dewey`, mais sa table de mapping Categories → CQL ne précise pas de correspondance. Le SDK n'en invente donc pas : comme pour toute catégorie sans mapping vérifié, `cql_field` vaut `None`.

`facets.raw_json` conserve la réponse JSON originale.

Si le service renvoie autre chose que le JSON attendu (une page HTML par exemple), le SDK lève `GallicaResponseError` au lieu de tenter de l'interpréter.

## Un résultat

Un résultat est un `SearchRecord` : le document, sa notice Dublin Core et ce que le service dit de lui.

```python
for record in results:
    print(record.ark, record.title)
    print(record.values("creator"))     # toutes les valeurs d'un champ
    print(record.first("date"))         # la première
    print(record.document_type, record.provenance, record.link)
```

- `ark` : l'ARK du document selon le service (`extraRecordData/uri`), à défaut celui de la notice. `None` quand il n'y en a pas de sûr (voir `problem`) ;
- `problem` : ce qui ne va pas dans la notice, quand une adresse n'est pas un ARK ou contredit les ARK de documents de `dc:identifier`. La notice est alors rendue sans ARK, dans `results.without_ark`, et les autres restent lisibles ; le rapport d'un parcours la cite dans `anomalies`. En mode strict, c'est une erreur (`GallicaIdentityError`) ;
- `dublin_core` : la notice, un `DublinCoreRecord` dont les champs sont répétables ;
- `periodical_ark` : pour un fascicule de presse, le titre auquel il appartient. Le SRU ne cite que lui dans `dc:identifier` (`…/ark:/12148/cb34428663h/date`) : l'ARK du numéro est dans `record.ark`, pas dans `record.dublin_core.ark` ;
- `position` : rang absolu dans l'ensemble des résultats, à partir de 1. La passerelle numérote `recordPosition` à partir de 0 **dans chaque page** (et non sur tout l'ensemble, comme le prévoit SRU 1.2) : le SDK vérifie cette suite et calcule la position absolue à partir de `startRecord`. `nextRecordPosition`, lui, est absolu ; le SDK vérifie qu'il suit la page reçue ;
- `extra` : `extraRecordData` tel quel ; raccourcis `document_type` (`typedoc`), `ocr_quality` (`nqamoyen`, contrôlé entre 0 et 100), `first_indexation_date` (date de mise en ligne), `provenance` et `link`.

**Partenaires.** Une notice de partenaire (provenance autre que Gallica) décrit un document qui n'est pas dans Gallica : son `uri` est l'identifiant OAI de l'entrepôt du partenaire, `ark` vaut `None` et `link` donne l'adresse du document chez lui. `results.arks` ne contient donc pas ces notices ; `results.without_ark` les liste, pour qu'un corpus tiré d'une recherche dise ce qu'il laisse de côté. Ces notices peuvent être très majoritaires : en décembre 2026, `dc.type all "monographie" and dc.source all "municipale"` en compte 109 571, dont 5 954 seulement d'un document hébergé dans Gallica. Le critère `provenance adj "bnf.fr"` ne garde que ces dernières.

`recordIdentifier` vaut littéralement `ark` dans les réponses : il n'est pas utilisé.

## Regroupement des résultats (`collapsing`)

Par défaut (`collapsing=True`), comme sur le site, certains résultats sont regroupés sous une seule notice : les volumes d'un ensemble, les numéros d'un périodique. `results.total` compte alors des **groupes**, pas des documents ; `results.total_uncollapsed` (`numberOfRecordsDecollapser`) donne le total sans regroupement. **Pour compter des documents ou constituer un corpus, passez `collapsing=False`** à `search()` ou `search_all()`. Exemple observé : `dc.title all "Etretat"` donne 311 résultats regroupés et 377 sans regroupement.

## Écrire une requête

Le SDK envoie la requête telle quelle. Pour y insérer une valeur venue d'ailleurs (un titre saisi, une cellule de tableur), utilisez `cql_quote()`, qui l'entoure de guillemets et échappe les siens :

```python
from gallica import cql_quote

titre = 'La plage d\'Etretat par l\'auteur de "Monsieur X et Mme ***"'
results = gallica.search(f"dc.title all {cql_quote(titre)}")
```

**Tri.** Il fait partie de la requête : `dc.title all "Etretat" sortby dc.date/sort.ascending` (ou `sort.descending`). Le service trie `dc.date` comme un texte : les dates incomplètes (`1...`, `19..`) passent avant les années complètes (observé en décembre 2026). Pour un ordre chronologique, voyez `record.publication_years`.

## Pagination paresseuse

Pour parcourir plus d'une page :

```python
with Gallica() as gallica:
    for record in gallica.search_all(
        'gallica all "Victor Hugo"',
        limit=200,
        page_size=50,
    ):
        print(record.ark, record.title)
```

`search_all()` ne charge pas toutes les notices à l'avance. Les pages SRU sont demandées au fur et à mesure de l'itération, une toutes les 6,7 s au plus.

`search_all()` vérifie en cours de route que le service tient parole et lève `GallicaIncompleteResultsError` (attributs `expected` et `received`) au lieu de s'arrêter en silence si :

- une page arrive vide avant le total annoncé ;
- le total change d'une page à l'autre ;
- une notice déjà reçue revient, sur n'importe quelle page précédente (comparaison par ARK) : des pages se chevauchent, donc d'autres notices manquent.

Un parcours **exhaustif** (sans `limit`) redemande le total une fois la dernière page reçue, ce qui coûte une requête SRU de plus. Le rapport du parcours, disponible une fois celui-ci terminé (épuisé, arrêté à `limit` ou interrompu par une erreur), dit ce qui a été obtenu :

```python
with Gallica() as gallica:
    walk = gallica.search_all('dc.title all "Etretat"', collapsing=False)
    notices = list(walk)
    report = walk.report
    print(report.status, report.received, report.total_at_start, report.total_at_end)
```

| `report.status` | Sens |
|---|---|
| `complete` | autant de notices que le total annoncé, sans répétition, et total inchangé à la fin |
| `limited` | parcours arrêté à `limit` : la requête a d'autres résultats, à partir de `next_record` |
| `complete_with_drift` | toutes reçues, mais le total recompté à la fin a changé : l'index a bougé pendant le parcours, l'ensemble obtenu n'est peut-être plus l'ensemble actuel (`anomalies` le décrit). En mode strict (`Gallica(strict=True)`), c'est une erreur |
| `incomplete` | parcours interrompu par une erreur, donnée par `anomalies` |

`complete` ne prouve pas plus que ce qu'il compte. Le service ne garantit pas l'ordre des résultats d'une page à l'autre : si une notice quitte l'index pendant qu'une autre y entre, le total ne bouge pas et le SDK ne peut pas le voir. Pour un corpus à publier, refaites le parcours et comparez les deux listes d'ARK.

**Reprise.** Une requête en échec (connexion, 5xx, pause trop longue) lève son erreur et laisse le parcours où il était : redemander la notice suivante renvoie la même page. Pour reprendre dans un autre processus, passez `report.next_record` à `search_all(..., start_record=...)` ; les notices d'avant ne sont alors plus comparées aux nouvelles. Une incohérence entre pages (`GallicaIncompleteResultsError`) est définitive : le parcours la lève à chaque appel.

Le rapport donne aussi la requête, `collapsing`, `limit`, les heures de début et de fin (UTC) et le nombre de notices reçues : de quoi décrire la constitution d'un corpus.

## Requêtes invalides

Une requête CQL que le service refuse lève `GallicaQueryError` quand la passerelle renvoie un diagnostic SRU, ou `GallicaServerError` (HTTP 500, non `retryable`) quand elle échoue sans diagnostic.

## Recherche vers corpus

```python
with Gallica() as gallica:
    results = gallica.search('gallica all "Verdun"', maximum_records=20)
    report = gallica.corpus(results).fetch(
        "./verdun-corpus",
    )
```

Le corpus prend les documents de Gallica de la page, fascicules de presse compris, et garde la trace de la requête. Les notices de partenaires, dont le document n'est pas dans Gallica, sont listées dans `corpus.selection["without_ark"]` et dans `results.without_ark`. `gallica.corpus(gallica.search_all(…))` prend toute une recherche.

## Export JSONL

```python
results.write_jsonl("./results.jsonl")
```

Chaque ligne donne la position, l'ARK, les valeurs Dublin Core (`fields`, en listes) et les données du service (`extra`). Le fichier apparaît complet ou pas du tout.

## Accès au XML source

La représentation structurée n'empêche pas les usages avancés :

```python
xml = results.raw_xml
```

Le XML original doit être utilisé lorsqu'un champ SRU n'est pas encore promu dans les modèles typés.
