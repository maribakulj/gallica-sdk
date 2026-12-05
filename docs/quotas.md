# Espacement des requêtes et nouvelles tentatives

Toutes les requêtes passent par un transport partagé (`Transport`) qui espace les appels, réessaie les erreurs passagères et convertit toute erreur en `GallicaError`. Aucune méthode du SDK ne contourne ce transport, y compris `Corpus.fetch`.

## Intervalles par défaut

Chaque requête réserve un créneau dans le compartiment `global` et dans le compartiment de son service, puis attend ce créneau.

| Compartiment | Services | Intervalle minimal |
|---|---|---:|
| `global` | toutes les requêtes | 1 s |
| `search` | SRU, catégories | 6,5 s |
| `text_document` | texte brut d'un document entier | 10,5 s |
| `text_view` | texte brut d'une vue | 3,1 s |
| `alto` | ALTO (`RequestDigitalElement`) | 10,5 s |
| `image_precomputed` | images précalculées | 1,25 s |
| `iiif_image` | images IIIF | 15 Mio par minute glissante |

Notice, pagination, table des matières, périodiques, ContentSearch, `info.json` et manifestes IIIF ne sont espacés que par `global`.

Ces valeurs sont dans `gallica.DEFAULT_INTERVALS`. Elles sont prudentes : un corpus de 300 vues avec texte et ALTO demande environ une heure. C'est voulu ; la passerelle est partagée.

## Un limiteur par processus

Par défaut, tous les clients `Gallica()` d'un même processus partagent le même limiteur (`gallica.shared_rate_limiter()`), y compris entre fils d'exécution. Ouvrir plusieurs clients ou plusieurs fils ne va donc pas plus vite. Le limiteur ne coordonne pas plusieurs processus : lancer dix scripts en parallèle multiplie le débit par dix, ce qu'il faut éviter.

## Changer l'espacement

Pour être plus discret que les valeurs par défaut :

```python
from gallica import DEFAULT_INTERVALS, Gallica, RateLimiter, Transport

limiter = RateLimiter({**DEFAULT_INTERVALS, "global": 2.0})
with Gallica(transport=Transport(limiter=limiter)) as gallica:
    ...
```

`Transport(intervals=...)` remplace tous les intervalles et désactive le budget d'octets des images. Ce raccourci sert aux tests (`intervals={}` supprime toute attente) ; pour un usage réel, passez un `RateLimiter` complet comme ci-dessus.

## Nouvelles tentatives

Après une erreur de connexion (DNS, TLS, coupure, délai dépassé) ou une réponse 429, 502, 503 ou 504, le transport réessaie jusqu'à `retries` fois (3 par défaut), avec une attente exponentielle bornée.

- `Retry-After` est respecté, en secondes ou en date HTTP. S'il demande plus de `max_retry_wait` secondes (60 par défaut), le SDK n'attend pas : il lève `GallicaRateLimitError` (avec `retry_after`) pour un 429, `GallicaServerError` pour un 502, 503 ou 504. Même chose quand les nouvelles tentatives sont épuisées.
- Après un 429, tout le limiteur fait une pause, pas seulement le compartiment concerné.
- Une réponse 500 de la passerelle n'est pas réessayée : elle signale une vue absente ou une requête invalide, et ne change pas en réessayant.

```python
transport = Transport(timeout=30, retries=5, max_retry_wait=120)
```

## Validation des réponses

Un statut 200 ne suffit pas. Chaque réponse est vérifiée avant d'être renvoyée : XML ALTO pour l'ALTO, image pour une image, structure attendue pour la recherche, la notice, la pagination et ContentSearch, notice du document demandé et non d'un autre. Une page de blocage anti-robot lève `GallicaBlockedError` ; une autre réponse inattendue lève `GallicaResponseError`. Une réponse de plus de 64 Mio (`max_response_bytes`) est refusée.

Le texte brut (`.texteBrut`) est du texte simple où `<br/>` marque les fins de ligne ; le SDK le convertit en texte ordinaire. Une page HTML à la place est rejetée.

## Ce que le SDK ne fait pas

- pas de parallélisme ;
- pas de téléchargement implicite de toutes les vues (`views="all"` doit être demandé) ;
- pas de garantie que ces intervalles suffiront toujours : en cas de 429 répétés, augmentez-les.
