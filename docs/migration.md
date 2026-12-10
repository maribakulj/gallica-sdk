# Passer de 0.2 à 1.0

La version 1.0 interroge la passerelle d'API de la BnF (`https://openapi.bnf.fr`) au lieu de `gallica.bnf.fr`, lève des erreurs typées et réduit la couche de description à `capabilities()`. La plupart des scripts ne changent pas ; ce guide liste ce qui casse.

## Adresses

Toutes les requêtes partent vers `https://openapi.bnf.fr`. `Gallica(base_url=...)` permet de viser une autre instance de la passerelle (tests, miroir) ; elle doit être une URL `http` ou `https` sans identifiants, paramètres ni fragment.

Les URL `gallica.bnf.fr` restent acceptées comme forme d'ARK : `gallica.document("https://gallica.bnf.fr/ark:/12148/bpt6k5738219s")` fonctionne.

## Constructeur

`transport` est désormais un argument nommé :

```python
Gallica(my_transport)            # 0.2
Gallica(transport=my_transport)  # 1.0
```

`Transport`, `RateLimiter`, `shared_rate_limiter` et `DEFAULT_INTERVALS` s'importent depuis `gallica`.

## Erreurs

En 0.2, une erreur HTTP sortait en `httpx.HTTPStatusError` et une coupure en `httpx.RequestError`. En 1.0, toutes les erreurs héritent de `GallicaError` (voir [`errors.md`](errors.md)) :

| 0.2 | 1.0 |
|---|---|
| `httpx.HTTPStatusError` 404 | `GallicaNotFoundError` |
| `httpx.HTTPStatusError` 401/403 | `GallicaAccessError` (`GallicaBlockedError` pour une page anti-robot) |
| `httpx.HTTPStatusError` 410 | `GallicaGoneError` |
| `httpx.HTTPStatusError` 429 | `GallicaRateLimitError` |
| `httpx.HTTPStatusError` 5xx | `GallicaServerError` |
| autre statut d'erreur | `GallicaHTTPError` |
| `httpx.RequestError` | `GallicaConnectionError` |

```python
# 0.2
except httpx.HTTPStatusError as exc:
    if exc.response.status_code == 404: ...

# 1.0
except GallicaNotFoundError: ...
```

Nouveaux cas d'erreur, qui passaient auparavant pour des résultats :

- un diagnostic SRU lève `GallicaQueryError` ;
- `search_all` et `search_text_all` lèvent `GallicaIncompleteResultsError` si le service s'arrête avant le total annoncé, si le total change en cours de route ou si des pages se chevauchent ;
- une notice OAIRecord qui concerne un autre document que celui demandé lève `GallicaIdentityError` (sous-classe de `GallicaResponseError`) ;
- un ARK qui n'en est pas un lève `ValueError` : un nom d'ARK Gallica commence par au moins deux lettres minuscules suivies d'un chiffre (`bpt6k5738219s`, `btv1b8427279v`, `cb344551004`). En 0.2, toute suite de lettres et de chiffres passait, y compris `"hello"`, `"services"` ou une forme en majuscules ;
- `Periodical.issue()` lève `GallicaAmbiguousIssueError` quand plusieurs numéros ont paru le même jour ;
- un argument du mauvais type (nombre non entier, `True` à la place d'un nombre, requête qui n'est pas une chaîne) lève `TypeError`, et une requête vide `ValueError`, avant toute requête. En 0.2, ces valeurs partaient vers le service.

Le transport ne réessaie plus les réponses 500 (déterministes sur la passerelle) ; il réessaie 429, 502, 503, 504 et les erreurs de connexion.

## Résultats de recherche

En 0.2, un résultat de recherche était un `DublinCoreRecord`. En 1.0, `results`, `results.records` et `search_all()` donnent des `SearchRecord` : `record.ark`, `record.title`, `record.values()` et `record.first()` s'écrivent comme avant ; le reste de la notice passe par `record.dublin_core` (`record.fields` devient `record.dublin_core.fields`). `record.ark` est désormais juste pour les fascicules de presse.

## Espacement des requêtes

En 0.2, seuls le texte brut et les images de plus de 1000 px étaient espacés (12,5 s, compartiments `text` et `iiif_hd`) ; les autres services ne l'étaient pas. En 1.0, chaque service a son intervalle, toutes les requêtes passent par un intervalle global, et un limiteur unique est partagé par tout le processus (voir [`quotas.md`](quotas.md)). Un script qui enchaînait des centaines de notices ou d'ALTO sans pause sera plus lent : c'est voulu.

`Transport(intervals=...)` prend les nouveaux noms de compartiments (`global`, `search`, `categories`, `document`, `text_document`, `text_view`, `alto`, `image_precomputed`, `iiif_image`, `iiif_info`, `iiif_manifest`, `iiif_alto`, voir [`quotas.md`](quotas.md)). Les anciennes clés `default`, `text` et `iiif_hd` sont acceptées mais n'ont plus d'effet. Comme en 0.2, `intervals` remplace tous les intervalles ; il désactive en plus le budget d'octets des images. Pour ralentir sans rien perdre, passez `limiter=RateLimiter({**DEFAULT_INTERVALS, ...})`.

En 0.2, le SDK attendait aussi longtemps que `Retry-After` le demandait. En 1.0, au-delà de `max_retry_wait` (60 s par défaut), il n'attend pas et lève l'erreur.

## Texte

- `Page.text()` renvoie le texte de la vue en texte simple (fins de ligne converties), et `""` pour une vue sans texte. En 0.2, il pouvait renvoyer la page HTML du service, et une réponse vide levait `GallicaResponseError`.
- `Document.text()` renvoie le texte du document entier, pages séparées par `\f` ; les vues sans texte sont sautées par le service, donc le n-ième morceau n'est pas forcément la n-ième vue.

## IIIF

`Document.iiif_manifest()` renvoie le manifeste IIIF Presentation 3 de la passerelle au lieu du manifeste Presentation 2 de `gallica.bnf.fr`. Le champ `version` disparaît de `IIIFPresentationManifest` et d'`IIIFImageInfo` : seule la version 3 est acceptée. `IIIFImageInfo.profiles` devient `profile` (une chaîne).

Nouveautés : `Page.iiif_alto()` et `Page.precomputed_image(size)`.

## Périodiques

`Periodical.issue(date)` rend un `Issue` (`issue.document`, `issue.label`, `issue.date`). Nouveaux : `years()`, `issues(year)`, `issues_on(date)`, `all_issues()`.

## Corpus

Un corpus téléchargé en 0.2 n'est pas repris par 1.0 : téléchargez-le dans un nouveau répertoire.

- Le texte est récupéré vue par vue : `text=True` exige `views` comme `alto` et `images`, et produit `documents/<ark>/pages/<vue>/text.txt` au lieu de `documents/<ark>/text.txt`.
- La pagination de chaque document est lue (et conservée) avant les pages ; `views="all"` traite toutes ses vues, et une vue demandée hors pagination est enregistrée comme échec `ViewNotFound`.
- Les images sont nommées par largeur : `pages/<vue>/image-<largeur>.jpg`.
- La reprise s'appuie sur le journal `artifacts.jsonl` ; `manifest.jsonl` (version 3) résume chaque document, avec des chemins relatifs au répertoire du corpus.
- Un seul processus écrit dans un répertoire : un second lève `CorpusLockedError`.
- Seules les erreurs du service (`GallicaError`) sont enregistrées par fichier ; une autre exception arrête l'exécution.
- `CorpusItemResult.text_path` devient `text_paths` (une entrée par vue).

## Description des opérations

La « référence programmable » et les preuves live de 0.2 sont supprimées. Il reste `capabilities()`, dont le contenu est lu dans le code.

| Supprimé | Remplacement |
|---|---|
| `programmable_reference()`, `ReferenceSpec` | `capabilities()` |
| `operational_contract()`, `operational_contracts()`, `OperationalContract` | `capabilities()` (champ `constraints`) |
| `evidence()`, `capability_evidence()`, `evidence_freshness()` et leurs types | aucun : les tests en direct tournent dans le workflow `live` |
| `build_evidence_attestation()`, `load_evidence_attestation()` | aucun |
| `gallica reference`, `gallica contract` | `gallica capabilities` |

Le format de chaque entrée de `capabilities()` a changé : voir [`agents.md`](agents.md).
