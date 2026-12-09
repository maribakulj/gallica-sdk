# Documents et pages

## Créer une façade Document

```python
from gallica import Gallica

with Gallica() as gallica:
    document = gallica.document("ark:/12148/bpt6k5738219s")
```

`gallica.document()` normalise l'ARK (forme nue, `ark:/12148/...` ou URL) et ne fait aucune requête. Un ARK mal formé lève `ValueError`.

## Métadonnées

```python
metadata = document.metadata()
print(metadata.record.title)
print(metadata.record.values("creator"))
print(metadata.indexing_mode)
print(metadata.ocr_quality)
```

`DocumentMetadata.raw_xml` conserve la réponse OAIRecord originale.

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
    print(page.order, page.number, page.pagination_type, page.legend)
```

`Pagination` expose notamment les informations de navigation du document, le nombre de vues image/audio et, lorsqu'elles sont présentes, les étiquettes de pagination logique de chaque vue. `Document.page_count()` est volontairement une simple projection de `Pagination.image_views` : il n'existe pas un second contrat Pagination caché uniquement pour compter les pages.

Le XML d'origine reste disponible dans `pagination.raw_xml`.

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

`pagination.has_toc` et `pagination.toc_location` permettent de savoir si le service Pagination signale une table des matières et à quelle vue elle est associée, sans télécharger le TOC lui-même.

## IIIF Presentation

```python
manifest = document.iiif_manifest()
print(manifest.version)        # "3" pour la passerelle
print(manifest.identifier)
print(manifest.canvas_count)   # nombre de vues décrites
```

Le manifeste vient du service IIIF Presentation 3 de la passerelle. `manifest.version` est lu dans le `@context` et la structure du document (`"2"`, `"3"` ou `"unknown"`) ; un manifeste qui mélange les marqueurs des deux versions est rejeté avec `GallicaResponseError`. Le SDK ne convertit pas d'une version à l'autre : le JSON d'origine est dans `manifest.raw_json`.

Un document à accès restreint lève `GallicaAccessError`.

## Texte du document entier

```python
text = document.text()
```

Les pages sont séparées par un saut de page (`\f`), mais le service saute les vues sans texte : le n-ième morceau n'est donc pas la n-ième vue. Tout le document arrive en une réponse, et ce service est espacé de 10,5 s (compartiment `text_document`). Pour le texte d'une vue précise, utilisez `Page.text()`.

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
alto_xml = page.alto()        # service OCR (RequestDigitalElement)
iiif_alto = page.iiif_alto()  # ALTO publié avec le manifeste IIIF
```

Les deux renvoient des octets XML, sans modèle ALTO intermédiaire. Une déclaration `ISO-8859-1` erronée sur un contenu UTF-8 est corrigée. Une vue sans ALTO, ou qui n'existe pas, lève `GallicaServerError` (HTTP 500, non `retryable`) ; vérifiez le numéro avec `page_count()`.

### IIIF info.json

```python
info = page.iiif_info()
print(info.width, info.height)  # dimensions de l'image en pleine résolution
print(info.version, info.identifier, info.profiles)
```

Le JSON d'origine est dans `info.raw_json`. Si les marqueurs de version (`@context`, `profile`) se contredisent, la réponse est rejetée.

### Image IIIF

```python
jpeg = page.image(width=1000)          # largeur en pixels, hauteur proportionnelle
png = page.image(width=600, fmt="png")
```

1000 px est la largeur par défaut. Les images IIIF partagent un budget de 12 Mo par minute (80 % des 15 Mo publiés) : une série d'images en haute résolution ralentit d'elle-même (voir [`quotas.md`](quotas.md)).

### Images précalculées

```python
thumbnail = page.precomputed_image("thumbnail")   # ou "lowres", "medres", "highres"
```

Images déjà calculées par Gallica, en quatre tailles fixes. Plus rapides à servir qu'une image IIIF à la demande.

## PDF

Le SDK ne fournit pas `Document.pdf()` : la passerelle de la BnF ne publie pas de service PDF.
