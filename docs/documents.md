# Documents et pages

## Créer une façade Document

```python
from gallica import Gallica

with Gallica() as gallica:
    document = gallica.document("ark:/12148/bpt6k5738219s")
```

`gallica.document()` normalise l'ARK (forme nue, `ark:/12148/...` ou URL) et ne fait aucune requête. Un ARK mal formé lève `ValueError`.

## Vocabulaire

| Mot | Sens dans le SDK |
|---|---|
| vue | une image du document, `f10` dans un lien Gallica. `Page` et `document.page(10)` désignent une **vue** : le nom suit l'usage des programmes (« page d'un document numérisé »), pas celui des catalogueurs |
| page, folio | ce qui est imprimé ou écrit sur l'objet : `pagination().pages[…].number`, et `views_of("12r")` dans l'autre sens |
| `page_count()` | le nombre de vues qui ont une image, reliure comprise ; pas un nombre de pages imprimées |
| `verified` | la réponse nomme l'ARK demandé (et la vue). Cela ne dit rien de la qualité de l'OCR ou de la notice |
| `complete` (recherche) | autant de notices reçues que le service en a annoncé ; il peut en oublier sans le dire |
| `complete` (corpus) | tout ce que le plan demandait est stocké, ou connu comme inexistant |

## Garder tout un lien Gallica : ResourceRef

`gallica.document()` ne garde que le nom de l'ARK. Pour conserver ce que dit un lien (vue `f10`, plage `f1n10`, format `.item` ou `.texteBrut`, termes cherchés `.item.r=Etretat`, dates d'un périodique `/date1840`, paramètres), utilisez `ResourceRef` : la lecture est sans perte et `permalink()` rend le lien, en `https`.

```python
from gallica import ResourceRef

ref = ResourceRef.parse("https://gallica.bnf.fr/ark:/12148/bpt6k5738219s/f10.item")
ref.ark, ref.view, ref.suffix   # ("bpt6k5738219s", 10, ".item")
ref.permalink()                 # "https://gallica.bnf.fr/ark:/12148/bpt6k5738219s/f10.item"
```

Le dernier caractère d'un nom d'ARK Gallica est un caractère de contrôle NOID calculé sur le reste du nom. `ResourceRef.parse()` le vérifie et refuse un ARK mal recopié (`ValueError`), sauf avec `verify_check_character=False`. `gallica.document()` ne refuse rien d'avance, mais si le service ne trouve pas le document (`GallicaNotFoundError`), le message dit quand ce caractère est faux.

## Métadonnées

```python
metadata = document.metadata()
print(metadata.record.title)
print(metadata.record.values("creator"))
print(metadata.indexing_mode)
print(metadata.ocr_quality)
```

`DocumentMetadata.raw_xml` conserve la réponse OAIRecord originale.

Au-delà du Dublin Core, la notice dit :

| Champ | Source | Exemple (`bpt6k5738219s`) |
|---|---|---|
| `document_type` | `typedoc` | `monographie` |
| `provenance` | `provenance` | `bnf.fr` (ou la bibliothèque partenaire) |
| `datestamp` | `header/datestamp` : dernière modification de la notice | `2018-04-26` |
| `first_indexation_date` | `first_indexation_date` : mise en ligne | `date(2010, 5, 3)` |
| `set_specs` | `header/setSpec` | `gallica:typedoc:monographies` |
| `announced_views` | `dc:format` « Nombre total de vues : n » | `374` |
| `catalogue_ark`, `catalogue_url` | `dc:relation` « Notice du catalogue » | `cb33539190h` |
| `visibility_rights` | `visibility_rights` | `all` |
| `indexing_mode`, `ocr_quality` | `mode_indexation`, `nqamoyen` (contrôlé entre 0 et 100) | `text`, `92.57` |

Ces dates ne se confondent pas : `record.first("date")` est la date de publication (`dc:date`, telle que cataloguée), `first_indexation_date` la mise en ligne, `datestamp` la dernière modification de la notice. Le format de `first_indexation_date` diffère selon le service (`DD/MM/YYYY` observé dans OAIRecord, `YYYY/MM/DD` dans le SRU) : le SDK rend une `date` dans les deux cas.

**Langue des valeurs.** Une notice répète certains champs dans plusieurs langues. `record.values("rights")` rend toutes les valeurs, `record.values("rights", lang="fre")` celles marquées `xml:lang="fre"`. `record.languages` donne la langue de chaque valeur, au même rang que `record.fields`. Ces marques viennent de la notice et sont parfois fausses (`dc:type` « monographie imprimée » y est aussi marqué `eng`).

**Années de publication.** `dc:date` est un texte : `1868`, `1840-01-02`, `1839-1840`, `1915-191.`, `19..`. `record.publication_years` en tire la première et la dernière année possibles (`19..` : 1900 et 1999), ou `None` quand la forme n'est pas reconnue. Ne triez pas sur le texte, et ne prenez pas une année possible pour une année attestée.

**Fascicules.** `metadata.periodical_ark` donne le titre de presse auquel appartient un numéro. La notice d'un titre entier porte elle aussi `document_type` `fascicule` : c'est son ARK (`cb…`) qui le distingue.

## Structure et pagination

Pour obtenir uniquement le nombre de vues image :

```python
count = document.page_count()
```

Pour exploiter la structure complète retournée par le service Pagination :

```python
pagination = document.pagination()

print(pagination.image_views)
print(pagination.first_displayed_page)
print(pagination.has_toc)
print(pagination.toc_location)

for page in pagination.pages:
    print(page.view, page.number, page.pagination_type, page.legend, page.width, page.height)
```

`page.width` et `page.height` sont les dimensions en pixels de l'image de la vue (`image_width`, `image_height`) : ce sont les dimensions de référence, celles de la page ALTO et du canvas IIIF.

La réponse est contrôlée : ordres de vue 1, 2, 3… sans répétition, dimensions positives, et autant de vues listées que `nbVueImages` en annonce (pour un document sans vue sonore). Si les rangs et les comptes se contredisent, aucun numéro de page ne peut être attribué à une vue avec certitude : `pagination.pages` est vide, `pagination.anomalies` dit pourquoi, et `image_views` reste utilisable, y compris par un corpus. Un document uniquement sonore (`nbVueImages` 0, `nbVueAudio` > 0) est accepté.

`page.view` est le numéro de la vue, celui de `f<n>` : c'est lui qu'il faut passer à `document.page(...)`. `page.order` est le rang donné par le service (`ordre`).

**Retrouver une page ou un folio.** `page.number` est le numéro porté par la page : `12`, `XII`, un folio (`12r`, `Iv`), une partie de la reliure (`Plat supérieur`), ou `NP` pour une page non numérotée. `page.pagination_type` vaut `A` (pages), `F` (folios) ou `N` (sans numéro) dans les documents observés. Un texte savant cite la page ou le folio, pas la vue :

```python
for view in pagination.views_of("12r"):   # plusieurs si la numérotation recommence
    print(document.page(view).text())
```

**Documents sonores avec images.** Les deux diffèrent, car le rang compte aussi les vues sonores, que la pagination ne liste pas. Un disque et sa pochette (`bpt6k127780h`, observé en décembre 2026) donnent deux plages sonores et deux images de rangs 3 et 4 ; ces images se demandent pourtant en `f1` et `f2`, comme dans le manifeste IIIF, et la passerelle refuse `f3`. `Pagination.image_views` et `views="all"` ne comptent que les images. Le SDK ne télécharge pas le son.

**Dimensions inconnues.** Le service répond parfois `-1` pour la largeur et la hauteur, y compris pour un document dont il donnait les dimensions la veille (observé en décembre 2026) : `width` et `height` valent alors `None`, et `page.iiif_info()` donne les dimensions.

Les octets reçus sont conservés dans `pagination.raw_content`, le texte dans `pagination.raw_xml`.

`Pagination` expose notamment les informations de navigation du document, le nombre de vues image/audio et, lorsqu'elles sont présentes, les étiquettes de pagination logique de chaque vue. `Document.page_count()` est volontairement une simple projection de `Pagination.image_views` : il n'existe pas un second contrat Pagination caché uniquement pour compter les pages.


## Table des matières

```python
toc = document.toc()
print(toc.format)
print(toc.well_formed)
print(toc.raw[:200])
```

Le service Gallica possède deux représentations historiques : certaines numérisations renvoient une table des matières HTML, d'autres une représentation TEI. Le SDK les distingue donc explicitement :

```python
if toc.format == "html":
    # contenu HTML historique ; well_formed vaut None
    ...
elif toc.format == "tei" and toc.well_formed:
    # TEI directement parsable comme XML
    ...
elif toc.format == "tei":
    # TEI identifiable mais XML amont mal formé ; le brut est préservé
    ...
```

Le SDK ne force pas HTML et TEI dans un modèle commun potentiellement destructeur. Il ne répare pas non plus silencieusement un TEI mal formé : `toc.raw` conserve exactement la représentation reçue et `toc.well_formed` indique si cette représentation TEI est directement parsable. Cette distinction est nécessaire parce que le service public peut actuellement livrer un document explicitement TEI dont le XML n'est pas strictement bien formé.

Pour une TEI bien formée, `toc.entries` donne les entrées (`TocEntry`) :

```python
for entry in toc.entries:
    print(entry.level, entry.title, entry.page_label, entry.view)
# 1 LA PLAGE D'ETRETAT 1 14
# 1 UNE HISTOIRE DE PIANO 245 258
```

Une entrée d'index peut avoir plusieurs renvois : `entry.targets` les donne tous (`label`, `view`, `media`, `file`) ; `entry.page_label` et `entry.view` sont ceux du premier. `entry.section` donne les titres des parties où se trouve l'entrée.

`page_label` est le numéro de page imprimé (le texte du renvoi) ; `view` la vue visée, lue dans le nom de l'image du renvoi (`FOREIGN (5738219/000014.TIF)` : vue 14). Les deux ne se confondent pas. `level` est la profondeur (`div0` : 1). L'identité est contrôlée : `text/@id` (`tdm.5738219`) et les renvois portent le numéro de l'ARK ; une table d'un autre document lève `GallicaIdentityError`.

La table d'un disque est lue de la même façon : une entrée par étiquette et par plage, avec sa face dans `section`. Ses renvois nomment un fichier (`000001.mp3`, `media="audio"`), pas une vue : `view` y vaut `None`. `toc.unread_links` compte les renvois que le SDK n'a rattachés à aucune entrée : s'il n'est pas nul, `entries` est incomplet et `toc.raw` fait foi.

`pagination.has_toc` et `pagination.toc_location` permettent de savoir si le service Pagination signale une table des matières et à quelle vue elle est associée, sans télécharger le TOC lui-même.

## IIIF Presentation

```python
manifest = document.iiif_manifest()
print(manifest.identifier)
print(manifest.canvas_count)   # nombre de vues décrites
```

Le manifeste vient du service IIIF Presentation 3 de la passerelle ; toute autre version est refusée (`GallicaResponseError`). Le JSON d'origine est dans `manifest.raw_json`.

`manifest.canvases` décrit chaque vue : `view` (lu dans l'id `…/f<n>/canvas`), `label`, `width`, `height` (ou `duration` pour une vue sonore) et `image_service`, le service IIIF Image de l'image peinte. Les canvas doivent être les vues 1, 2, 3… dans l'ordre, avec un id et une taille positive.

### Droits et mention de source

```python
rights = manifest.rights
print(rights.uri)           # http://rightsstatements.org/vocab/NoC-NC/1.0/
print(rights.attribution)   # « Bibliothèque nationale de France, département … »
print(rights.providers)     # ("BNF Gallica",)
```

`rights.uri` est la déclaration de droits du manifeste (RightsStatements.org ou Creative Commons) ; `rights.statement` la mention à afficher avec la ressource (`requiredStatement`) ; `rights.providers` le fournisseur. La notice OAI porte de son côté `metadata.record.values("rights")` (« domaine public »). Reprenez la mention de source dans toute réutilisation.

**L'accès technique ne vaut pas autorisation de réutilisation** : un document consultable par l'API peut être soumis à des conditions (usage non commercial, par exemple). Lisez la déclaration de droits et les [conditions d'utilisation des API Gallica](https://api.bnf.fr/fr/conditions-dutilisation-et-quotas-des-api-gallica).

Un document à accès restreint lève `GallicaAccessError`.

## Texte du document entier

```python
text = document.text()
```

**Service déprécié par la BnF** : `document.text()` émet un `DeprecationWarning`. Les pages sont séparées par un saut de page (`\f`), mais le service saute les vues sans texte : le n-ième morceau n'est donc pas la n-ième vue, et ce texte ne peut être ni rattaché à des vues ni vérifié. Tout le document arrive en une réponse, et ce service est espacé de 11,1 s (compartiment `text_document`). Préférez `Page.text()` ou, pour un travail scientifique, `Page.alto()` : texte localisé, identifiable et daté.

## Recherche dans l'OCR

Une recherche sans page retourne les pages contenant le terme ainsi qu'un extrait HTML surligné :

```python
matches = document.search_text("falaises")
print(matches.total)

for item in matches:
    print(item.view, item.content_html)   # item.view : numéro de vue (64 pour "PAG_64")
```

`item.page_id` est l'identifiant renvoyé par le service (`"PAG_64"`) ; `item.view` en donne le numéro de vue, utilisable avec `document.page(item.view)` ou `search_text(..., page=item.view)`. Sans `page=`, le service fait une seule requête (service des occurrences) et ne renvoie ni rectangles ni `alto_id` : `item.matches` est vide et `item.alto_id` vaut `None`.

Une réponse peut ne contenir qu'une partie des résultats. Pour tout parcourir sans gérer `startResult` :

```python
views = sorted({item.view for item in document.search_text_all("falaises") if item.view})
```

`search_text_all` lève `GallicaIncompleteResultsError` s'il n'obtient pas le total annoncé (`matches.total`) : sans `limit=`, un parcours arrivé au bout sans erreur est complet.

L'itérateur est paresseux et ne demande une nouvelle page de résultats que lorsqu'elle est nécessaire.

Pour obtenir les rectangles des occurrences sur une vue, passez son numéro de vue dans `page=` (une requête au service des positions) :

```python
result = document.search_text("Etretat", page=10)
item = result.items[0]
print(item.page_width, item.page_height)

for match in item.matches:
    print(match.alto_id, match.hpos, match.vpos, match.width, match.height)
```

`page_width` et `page_height` correspondent aux dimensions du fichier master. Chaque `ContentSearchMatch` représente un rectangle OCR dans ce même repère. Une page peut contenir plusieurs occurrences, elles sont donc conservées dans `item.matches` plutôt qu'aplaties en un unique rectangle.

Avec `page=`, `item.alto_id` contient le texte de `<altoid>` lorsqu'il existe, sinon l'identifiant de la première occurrence. Le XML ContentSearch d'origine reste disponible via `result.raw_xml`.

Du mot aux rectangles, en 1 + n requêtes :

```python
with Gallica() as gallica:
    document = gallica.document("bpt6k5738219s")
    # 1 requête par tranche de résultats
    views = sorted({item.view for item in document.search_text_all("falaises") if item.view})
    for view in views[:3]:
        # 1 requête par vue
        for item in document.search_text("falaises", page=view):
            for match in item.matches:
                print(view, match.hpos, match.vpos, match.width, match.height)
```

## Occurrences localisées : Evidence

`Page.evidence(query)` localise chaque occurrence d'une recherche sur une vue et rend des objets vérifiables :

```python
page = gallica.document("bpt6k5738219s").page(10)
for evidence in page.evidence("Etretat"):
    print(evidence.region.iiif_region)   # 447,882,471,70 : pixels de l'image entière
    print(evidence.image_url)            # URL IIIF de la région, dans les limites publiées
    print(evidence.canvas_target)        # …/f10/canvas#xywh=447,882,471,70
    print(evidence.permalink)            # https://gallica.bnf.fr/ark:/12148/bpt6k5738219s/f10.item
    print(evidence.alto_id, evidence.identity, evidence.retrieved_at)
```

Deux requêtes : ContentSearch avec positions, puis `info.json` pour la taille de l'image (aucune s'il n'y a pas d'occurrence). Les boîtes ContentSearch sont exprimées dans l'espace de la page (`p_width` × `p_height`) ; le SDK les ramène dans l'espace de l'image et **refuse** la conversion si les deux espaces n'ont pas le même rapport d'aspect (à 1 % près) : ils ne décriraient pas la même surface. `evidence.identity` est le plus faible des deux statuts : au mieux `partial`, car ContentSearch ne nomme que la vue.

`Region` et `CoordinateSpace` (module `gallica.geometry`) servent aussi directement : une région connaît son espace, ne peut pas en sortir, et ne change d'espace que par `scaled_to()`.

## Pages

```python
page = document.page(10)
```

Les vues sont numérotées à partir de 1, comme dans les URL Gallica (`f10`). `document.page()` ne fait aucune requête.

### Texte d'une vue

```python
page_text = page.text()
```

Texte simple UTF-8 : les fins de ligne du service (`<br/>`) deviennent des sauts de ligne. Une vue sans texte renvoie `""`. Le service répond de la même façon pour une vue qui n'existe pas : vérifiez le numéro avec `document.page_count()` si vous n'en êtes pas sûr (`Corpus` le fait pour vous).

### ALTO

```python
alto = page.alto()            # service OCR (RequestDigitalElement)
print(alto.text())            # le texte, mots coupés réunis
for word in alto.words:
    print(word.text, word.confidence, word.box)
open("f10.xml", "wb").write(alto.xml)
```

`page.alto()` rend un `AltoPage` : le fichier (`xml`), ses blocs, lignes et mots (`blocks`, `lines`, `words`), les dimensions et l'unité de la page, la date et le logiciel de l'océrisation (`processing_date`, `software`). `page.iiif_alto()` lit de la même façon l'ALTO publié avec le manifeste IIIF. Une déclaration `ISO-8859-1` erronée sur un contenu UTF-8 est corrigée. Une vue qui n'existe pas lève `GallicaNotFoundError`.

- **Mots coupés en fin de ligne.** `text()` écrit le mot entier sur la première ligne, tel que le donne le fichier (`SUBS_CONTENT`). `text(join_hyphens=False)` rend les lignes telles qu'imprimées. Un mot dont l'autre moitié est sur une autre page reste coupé. Dans l'ALTO de la BnF, `CONTENT` contient déjà le trait d'union que l'élément `HYP` répète : il n'est écrit qu'une fois.
- **Ordre de lecture.** Celui du fichier. Sur une page de presse, l'ordre des colonnes choisi par l'océrisation peut être faux ; les boîtes (`box`) permettent d'en reconstruire un autre.
- **Confiance.** `confidence` (`WC`, de 0 à 1) et `mean_confidence` viennent du logiciel d'océrisation. Ce ne sont pas des taux d'exactitude, et deux logiciels ne les calculent pas de la même façon : ne comparez pas deux documents océrisés à des dates différentes sur cette base. La même réserve vaut pour `nqamoyen`, dont la BnF ne publie pas la définition.

Un document sans OCR lève `GallicaNoOcrError`. `document.pagination().has_content` l'annonce presque toujours : dans le banc documentaire de décembre 2026, il vaut `False` pour tous les documents sans ALTO (images, cartes, manuscrits, partitions, disques, microfilms et imprimés non océrisés), mais aussi pour un document dont l'ALTO est servi (`bpt6k426164t`). Un `False` ne prouve donc pas l'absence d'OCR : `Page.alto()` ne lève `GallicaNoOcrError` que si le texte de la vue est vide lui aussi. Pour un document entier, `Corpus` compare en plus la notice et plusieurs vues ([`corpus.md`](corpus.md)). Pour certains documents (enregistrements sonores, presse sous conditions d'utilisation particulières), la passerelle refuse l'ALTO : `GallicaAccessError` (403), parfois pour certaines vues seulement. Dans un document avec OCR, une vue sans texte (page blanche) a un ALTO valide, sans mot.

### IIIF info.json

```python
info = page.iiif_info()
print(info.width, info.height)  # dimensions de l'image en pleine résolution
print(info.identifier, info.profile)   # profile : niveau de conformité IIIF ("level2")
```

La réponse doit se déclarer IIIF Image 3 (`@context`). Le JSON d'origine est dans `info.raw_json`.

### Image IIIF

```python
jpeg = page.image(width=1000)          # largeur en pixels, hauteur proportionnelle
haut = page.image(height=1400)         # ou la hauteur
png = page.image(width=600, fmt="png") # jpg, png ou webp
```

1000 px est la largeur par défaut. La passerelle n'agrandit jamais : pour une vue plus étroite que la largeur demandée, le SDK lit son `info.json` (une requête de plus) et rend l'image à sa largeur d'origine. Les images IIIF partagent un budget de 13,5 Mo par minute (90 % des 15 Mo publiés) : une série d'images en haute résolution ralentit d'elle-même (voir [`quotas.md`](quotas.md)).

**Une région, en pleine résolution.** La passerelle sert au plus 1500 px par côté : une page entière arrive donc réduite, mais pas une région. `region=` accepte une `Region`, dans l'espace de n'importe quelle version de la page :

```python
from gallica import Region

for evidence in page.evidence("Etretat"):          # une occurrence
    crop = page.image(region=evidence.region.padded(20))

alto = page.alto()                                  # un mot, une ligne ou un bloc de l'ALTO
word = alto.words[0]
if word.box is not None:
    crop = page.image(region=Region.from_alto(alto, word.box))

for tile in page.tiles():                           # toute la page, sans réduction
    content = page.image(region=tile)               # à placer en (tile.x, tile.y)
```

Le SDK lit la taille de l'image (`info.json`, une requête, gardée dix minutes) et ramène la région dans cet espace. Il refuse une région dont l'espace n'a pas le même rapport d'aspect que l'image (`GeometryError`). La rotation et les niveaux de gris ne sont pas proposés : faites-les après téléchargement, depuis la même source.

### Images précalculées

```python
thumbnail = page.precomputed_image("thumbnail")   # ou "lowres", "medres", "highres"
```

Images déjà calculées par Gallica, en quatre tailles fixes. Plus rapides à servir qu'une image IIIF à la demande.

## PDF

Le SDK ne fournit pas `Document.pdf()` : la passerelle de la BnF ne publie pas de service PDF.
