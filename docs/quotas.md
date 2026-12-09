# Espacement des requêtes et nouvelles tentatives

Toutes les requêtes passent par un transport partagé (`Transport`) qui espace les appels, réessaie les erreurs passagères et convertit toute erreur en `GallicaError`. Aucune méthode du SDK ne contourne ce transport, y compris `Corpus.fetch`.

## Quotas publiés et intervalles par défaut

La BnF publie les quotas des API Gallica de la passerelle sur la page [Conditions d'utilisation et quotas des API Gallica](https://api.bnf.fr/fr/conditions-dutilisation-et-quotas-des-api-gallica). Le SDK les reprend tels quels dans `gallica.quotas` (relevé du 9 décembre 2026) et en déduit son espacement : il n'en utilise que **80 %**, pour deux raisons publiées par la BnF elle-même :

- le plafond global est **commun à l'adresse IP publique** : tous les programmes d'un laboratoire ou d'une bibliothèque derrière la même adresse partagent la même enveloppe ;
- les compteurs de la passerelle peuvent s'actualiser avec un léger décalage.

Chaque requête réserve un créneau dans le compartiment `global` et dans le compartiment de son opération, puis attend ce créneau. L'intervalle vaut `60 / (quota publié × 0,8)` secondes.

| Compartiment | Opérations | Quota publié (requêtes/min/IP) | Intervalle par défaut |
|---|---|---:|---:|
| `global` | toutes les requêtes | 150 | 0,5 s |
| `search` | SRU | 10 | 7,5 s |
| `categories` | Categories | 10 | 7,5 s |
| `document` | notice (OAIRecord), pagination, table des matières, fascicules, ContentSearch | aucun quota propre | `global` seulement |
| `text_document` | texte brut d'un document entier (service déprécié) | 6 | 12,5 s |
| `text_view` | texte brut d'une vue | 20 | 3,75 s |
| `alto` | ALTO (`RequestDigitalElement`) | 6 | 12,5 s |
| `image_precomputed` | images précalculées (les quatre tailles partagent l'enveloppe) | 50 | 1,5 s |
| `iiif_image` | IIIF Image, transformation | 100 | 0,75 s |
| `iiif_info` | IIIF Image, `info.json` | 100 | 0,75 s |
| `iiif_manifest` | IIIF Presentation, `manifest.json` | 5 | 15 s |
| `iiif_alto` | IIIF Presentation, `f{vue}/alto.xml` | 5 | 15 s |
| `iiif_toc`, `iiif_supplementing`, `iiif_olr`, `iiif_epub`, `iiif_daisy` | autres ressources IIIF Presentation (chacune son enveloppe) | 5 | 15 s |

IIIF Image a en plus un plafond de volume : **15 Mo par minute**, en unités décimales (15 000 000 octets). Le SDK s'accorde 12 000 000 octets par minute glissante.

Ces valeurs sont dans `gallica.DEFAULT_INTERVALS`. Pour une autre marge, `gallica.quotas.intervals_for(share)` et `gallica.quotas.image_bytes_for(share)` recalculent tout à partir des quotas publiés (voir plus bas). Un corpus de 300 vues avec texte et ALTO demande plus d'une heure : c'est voulu, la passerelle est partagée.

La BnF rappelle que les collectes massives relèvent d'autres dispositifs (entrepôts OAI-PMH, jeux de données, accompagnement des projets) et qu'on peut lui écrire à `api@bnf.fr`.

## Un limiteur par processus

Par défaut, tous les clients `Gallica()` d'un même processus partagent le même limiteur (`gallica.shared_rate_limiter()`), y compris entre fils d'exécution. Ouvrir plusieurs clients ou plusieurs fils ne va donc pas plus vite. Le limiteur ne coordonne pas plusieurs processus : lancer dix scripts en parallèle multiplie le débit par dix, ce qu'il faut éviter.

## Changer l'espacement

Pour être plus discret que les valeurs par défaut, par exemple quand plusieurs scripts tournent derrière la même adresse IP :

```python
from gallica import DEFAULT_INTERVALS, Gallica, RateLimiter, Transport
from gallica.quotas import image_bytes_for, intervals_for

# la moitié de chaque quota publié
limiter = RateLimiter(intervals_for(0.5), image_bytes_per_minute=image_bytes_for(0.5))
# ou seulement un intervalle global plus long
limiter = RateLimiter({**DEFAULT_INTERVALS, "global": 2.0})
with Gallica(transport=Transport(limiter=limiter)) as gallica:
    ...
```

`share` doit être compris entre 0 (exclu) et 1 : le SDK ne propose pas de dépasser les quotas publiés.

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

Un statut 200 ne suffit pas, mais les contrôles actuels sont **superficiels** ; la feuille de route (chantier C) les renforce. Aujourd'hui :

- une image est acceptée si son `Content-Type` est `image/*` ou si ses premiers octets ressemblent à une signature d'image : le contenu n'est pas décodé et ses dimensions ne sont pas vérifiées ;
- un ALTO est accepté s'il s'agit de XML bien formé dont la racine s'appelle `alto` : l'espace de noms, la page et la géométrie ne sont pas vérifiés ;
- la recherche, la pagination et ContentSearch doivent avoir la structure attendue ;
- une notice qui cite un autre ARK que celui demandé est refusée, mais une notice qui ne cite aucun ARK est acceptée.

Une page de blocage anti-robot lève `GallicaBlockedError` ; une autre réponse inattendue lève `GallicaResponseError`. Une réponse de plus de 64 Mio (`max_response_bytes`) est refusée.

Le texte brut (`.texteBrut`) est du texte simple où `<br/>` marque les fins de ligne ; le SDK le convertit en texte ordinaire. Une page HTML à la place est rejetée.

## Ce que le SDK ne fait pas

- pas de parallélisme ;
- pas de téléchargement implicite de toutes les vues (`views="all"` doit être demandé) ;
- pas de garantie que ces intervalles suffiront toujours : en cas de 429 répétés, augmentez-les.
