# Erreurs

Une panne, un document absent ou une réponse incohérente ne passent pas pour un résultat vide : chacun lève une exception typée. Dans l'autre sens, une absence normale ne passe pas pour une panne : un document sans OCR lève `GallicaNoOcrError`, et `Corpus` l'enregistre comme une absence, pas comme un échec. Seule limite, imposée par le service : le texte d'une vue qui n'existe pas arrive vide, comme celui d'une vue sans texte (voir le tableau). Aucune exception `httpx` ne sort de l'API publique.

## Hiérarchie

```text
GallicaError                        base de toutes les erreurs du SDK
├── GallicaConnectionError          service injoignable (DNS, TLS, coupure, délai)   retryable, sauf certificat refusé
├── GallicaHTTPError                statut HTTP d'erreur : status_code, url, reference, detail
│   ├── GallicaNotFoundError        404 : document ou ressource inexistants (vue inexistante : voir le tableau)
│   ├── GallicaNoOcrError           document sans OCR, donc sans ALTO
│   ├── GallicaGoneError            410 : document retiré de la consultation en ligne
│   ├── GallicaAccessError          401 ou 403 : accès restreint
│   │   └── GallicaBlockedError     page de blocage anti-robot au lieu du service
│   ├── GallicaRedirectError        redirection vers une autre ressource : location, ark
│   ├── GallicaRateLimitError       429 persistant ou Retry-After trop long : retry_after   retryable
│   └── GallicaServerError          5xx ; retryable seulement pour 502, 503, 504
└── GallicaResponseError            réponse reçue mais contenu inattendu
    ├── GallicaIdentityError        réponse sur une autre ressource que celle demandée (ou invérifiable en mode strict) : evidence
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
| argument du mauvais type (vue, largeur, nombre de résultats non entiers, requête qui n'est pas une chaîne, date qui n'est pas une `date`) | `TypeError` avant toute requête |
| valeur hors limites (vue ou largeur inférieure à 1, `maximum_records` hors de 1 à 50, requête vide) | `ValueError` avant toute requête |
| requête CQL invalide | `GallicaQueryError`, ou `GallicaServerError` (500) selon la réponse de la passerelle |
| `Page.alto()` sur un document sans OCR | `GallicaNoOcrError`. Le service répond par un 500 générique ; le SDK lit alors la pagination, dont `hasContent` vaut `false`, et le texte de la vue, qui est vide (deux requêtes de plus) |
| `Page.alto()` sur une vue qui n'existe pas | `GallicaNotFoundError` |
| `Page.alto()`, autre réponse 500 | `GallicaServerError` : panne du service |
| vue sans texte | pas d'erreur : `Page.text()` renvoie `""` |
| vue qui n'existe pas, avec `Page.text()` | `""` aussi : le service ne distingue pas ce cas ; vérifiez avec `page_count()` (`Corpus` le fait) |
| document à accès restreint | `GallicaAccessError` |
| redirection vers un autre document, une autre vue ou un autre serveur | `GallicaRedirectError`, sans suivre la redirection : `location` donne la cible, `ark` le document qu'elle désigne (par exemple un ARK qui en remplace un autre). Demandez-le explicitement s'il convient |
| notice, pagination, ALTO, `info.json`, manifeste, résultat ContentSearch ou liste de fascicules qui désigne une autre ressource que celle demandée | `GallicaIdentityError` (voir [`identite.md`](identite.md)) |
| page HTML, JSON ou XML d'erreur au lieu d'ALTO, d'image ou de texte | `GallicaResponseError` |
| image tronquée, d'un autre format ou d'une autre largeur que demandé | `GallicaResponseError` |
| ALTO sans espace de noms connu, sans page, ou dont les mots sortent de la page | `GallicaResponseError` ; `exc.content` donne le fichier tel que reçu, pour le lire sans le SDK |
| certificat TLS refusé (proxy, autorité inconnue de la machine) | `GallicaConnectionError`, non `retryable` et jamais réessayée : c'est la configuration de la machine qu'il faut corriger |
| région hors de l'image, taille ou marge impossible, rapport d'aspect différent | `GeometryError` (une `ValueError`), avant toute requête d'image |
| `search_all` ou `search_text_all` interrompu avant le total annoncé, total qui change, pages qui se chevauchent ou se répètent | `GallicaIncompleteResultsError` |
| requête en échec pendant `search_all` | l'erreur du service ; redemander la notice suivante reprend le parcours à la même page (voir [`search.md`](search.md)) |
| pause de plus de `max_pause` demandée par la passerelle pendant `Corpus.fetch` | `GallicaRateLimitError` : l'exécution s'arrête sans rien marquer en échec, la même commande reprend plus tard |
| plusieurs numéros d'un périodique le même jour avec `issue()` | `GallicaAmbiguousIssueError` (`arks` les nomme) : utiliser `issues_on()` |

## Valeurs absentes normales

Certaines absences ne sont pas des erreurs :

- `Periodical.issue(date)` renvoie `None` si aucun numéro n'a paru ce jour-là ;
- `Page.text()` renvoie `""` pour une vue sans texte ;
- un champ Dublin Core absent donne `None` ou un tuple vide.

## Corpus

`Corpus.fetch()` enregistre les erreurs du service (`GallicaError`) fichier par fichier et continue avec les fichiers et documents suivants. Une vue demandée au-delà de la pagination du document est enregistrée comme échec `ViewNotFound`, sans requête. Si la pagination échoue, les pages du document ne sont pas demandées : l'échec de la pagination est le seul enregistré pour elles. Les autres exceptions (bug, disque plein, `Ctrl-C`) arrêtent l'exécution ; la reprise repart du journal.

```python
with Gallica() as gallica:
    report = gallica.corpus(["bpt6k5738219s"]).fetch("./corpus", text=True, views=[1, 2])

for item in report.failures:
    for failure in item.failure_details:
        print(item.ark, failure.kind, failure.parameters, failure.error_type,
              failure.status_code, failure.retryable, failure.message)

to_retry = [item.ark for item in report.retryable]
```

Voir [`corpus.md`](corpus.md).

## Données non modélisées

Les objets issus de SRU, OAIRecord, Pagination et ContentSearch conservent la réponse d'origine dans `raw_xml`, ceux issus de JSON dans `raw_json`. Si une information n'a pas de champ typé, cherchez-la là plutôt que de conclure qu'elle n'existe pas.
