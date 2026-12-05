# Erreurs

Le SDK ne renvoie jamais une valeur vide à la place d'une erreur. Une panne, un document absent et une réponse incohérente lèvent chacun une exception typée. Aucune exception `httpx` ne sort de l'API publique.

## Hiérarchie

```text
GallicaError                        base de toutes les erreurs du SDK
├── GallicaConnectionError          service injoignable (DNS, TLS, coupure, délai)   retryable
├── GallicaHTTPError                statut HTTP d'erreur : status_code, url, reference, detail
│   ├── GallicaNotFoundError        404 : document, vue ou ressource inexistants
│   ├── GallicaGoneError            410 : document retiré de la consultation en ligne
│   ├── GallicaAccessError          401 ou 403 : accès restreint
│   │   └── GallicaBlockedError     page de blocage anti-robot au lieu du service
│   ├── GallicaRateLimitError       429 au-delà de l'attente autorisée : retry_after   retryable
│   └── GallicaServerError          5xx ; retryable pour 502, 503, 504, pas pour 500
└── GallicaResponseError            réponse reçue mais contenu inattendu
    ├── GallicaQueryError           requête de recherche refusée (diagnostic SRU)
    └── GallicaIncompleteResultsError  parcours interrompu avant le total annoncé : expected, received

CorpusLockedError (RuntimeError)    un autre processus écrit déjà dans le répertoire du corpus
```

`error.retryable` indique si refaire la même requête plus tard peut réussir. Le transport a déjà réessayé les erreurs passagères avant de les lever (voir [`quotas.md`](quotas.md)).

`reference` et `detail` reprennent, quand la passerelle les fournit, sa référence d'erreur et son explication courte : utiles pour signaler un problème.

```python
from gallica import Gallica, GallicaAccessError, GallicaError, GallicaNotFoundError

with Gallica() as gallica:
    page = gallica.document("bpt6k5738219s").page(10)
    try:
        alto = page.alto()
    except GallicaNotFoundError:
        alto = None
    except GallicaAccessError as error:
        print("accès restreint :", error.status_code)
        raise
    except GallicaError as error:
        if error.retryable:
            ...  # réessayer plus tard
        raise
```

## Cas fréquents

| Situation | Erreur |
|---|---|
| ARK mal formé (`"hello"`, `"services"`) | `ValueError` avant toute requête |
| numéro de vue non entier | `TypeError` ; vue inférieure à 1 : `ValueError` |
| `maximum_records` hors de 1 à 50 | `ValueError` |
| requête CQL invalide | `GallicaQueryError`, ou `GallicaServerError` (500) selon la réponse de la passerelle |
| vue sans ALTO | `GallicaServerError` (500, non `retryable`) |
| vue sans texte | pas d'erreur : `Page.text()` renvoie `""` |
| document à accès restreint | `GallicaAccessError` |
| notice d'un autre document que celui demandé | `GallicaResponseError` |
| page HTML au lieu d'ALTO, d'image ou de texte | `GallicaResponseError` |
| `search_all` ou `search_text_all` interrompu avant le total annoncé | `GallicaIncompleteResultsError` |
| plusieurs numéros d'un périodique le même jour avec `issue()` | `GallicaError` : utiliser `issues_on()` |

## Valeurs absentes normales

Certaines absences ne sont pas des erreurs :

- `Periodical.issue(date)` renvoie `None` si aucun numéro n'a paru ce jour-là ;
- `Page.text()` renvoie `""` pour une vue sans texte ;
- un champ Dublin Core absent donne `None` ou un tuple vide.

## Corpus

`Corpus.fetch()` enregistre les erreurs du service (`GallicaError`) fichier par fichier et continue avec les fichiers et documents suivants. Les autres exceptions (bug, disque plein, `Ctrl-C`) arrêtent l'exécution ; la reprise repart du journal.

```python
report = corpus.fetch("./corpus", text=True, views=[1, 2])

for item in report.failures:
    for failure in item.failure_details:
        print(item.ark, failure.kind, failure.parameters, failure.error_type,
              failure.status_code, failure.retryable, failure.message)

to_retry = [item.ark for item in report.retryable]
```

Voir [`corpus.md`](corpus.md).

## Données non modélisées

Les objets issus de SRU, OAIRecord, Pagination et ContentSearch conservent la réponse d'origine dans `raw_xml`, ceux issus de JSON dans `raw_json`. Si une information n'a pas de champ typé, cherchez-la là plutôt que de conclure qu'elle n'existe pas.
