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
- `search_all` et `search_text_all` lèvent `GallicaIncompleteResultsError` si le service s'arrête avant le total annoncé ;
- une notice OAIRecord qui concerne un autre document que celui demandé lève `GallicaResponseError` ;
- un ARK qui n'en est pas un (`"hello"`, `"services"`) lève `ValueError` ;
- `Periodical.issue()` lève `GallicaError` quand plusieurs numéros ont paru le même jour.

Le transport ne réessaie plus les réponses 500 (déterministes sur la passerelle) ; il réessaie 429, 502, 503, 504 et les erreurs de connexion.

## Espacement des requêtes

Les requêtes sont désormais espacées par défaut, par un limiteur partagé par tout le processus (voir [`quotas.md`](quotas.md)). Un script qui enchaînait des centaines de requêtes sans pause sera plus lent : c'est voulu. L'ancien réglage par compartiments `text` et `iiif_hd` n'existe plus.

## Texte

- `Page.text()` renvoie le texte de la vue en texte simple (fins de ligne converties), et `""` pour une vue sans texte. En 0.2, il pouvait renvoyer la page HTML du service.
- `Document.text()` renvoie le texte du document entier, pages séparées par `\f`.

## IIIF

`Document.iiif_manifest()` renvoie le manifeste IIIF Presentation 3 de la passerelle (`manifest.version == "3"`), au lieu du manifeste Presentation 2 de `gallica.bnf.fr`. Les champs du modèle ne changent pas.

Nouveautés : `Page.iiif_alto()` et `Page.precomputed_image(size)`.

## Périodiques

`Periodical.issue(date)` existe toujours. Nouveaux : `years()`, `issues(year)`, `issues_on(date)`.

## Corpus

Un corpus téléchargé en 0.2 n'est pas repris par 1.0 : téléchargez-le dans un nouveau répertoire.

- Le texte est récupéré vue par vue : `text=True` exige `views` comme `alto` et `images`, et produit `documents/<ark>/pages/<vue>/text.txt` au lieu de `documents/<ark>/text.txt`.
- `views="all"` traite toutes les vues après avoir lu la pagination.
- Les images sont nommées par largeur : `pages/<vue>/image-<largeur>.jpg`.
- La reprise s'appuie sur le journal `artifacts.jsonl` ; `manifest.jsonl` (version 3) résume chaque document.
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
