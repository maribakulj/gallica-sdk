# Espacement des requêtes et nouvelles tentatives

Toutes les requêtes passent par un transport partagé (`Transport`) qui espace les appels, réessaie les erreurs passagères et convertit toute erreur en `GallicaError`. Aucune méthode du SDK ne contourne ce transport, y compris `Corpus.fetch`.

## Quotas publiés et intervalles par défaut

La BnF publie les quotas des API Gallica de la passerelle sur la page [Conditions d'utilisation et quotas des API Gallica](https://api.bnf.fr/fr/conditions-dutilisation-et-quotas-des-api-gallica). Le SDK les reprend tels quels dans `gallica.quotas` (relevé du 9 décembre 2026) et en déduit son espacement : il n'en utilise que **90 %**, pour deux raisons publiées par la BnF elle-même :

- le plafond global est **commun à l'adresse IP publique** : tous les programmes d'un laboratoire ou d'une bibliothèque derrière la même adresse partagent la même enveloppe ;
- les compteurs de la passerelle peuvent s'actualiser avec un léger décalage.

Chaque requête réserve un créneau dans le compartiment `global` et dans le compartiment de son opération, puis attend ce créneau. L'intervalle vaut `60 / (quota publié × 0,9)` secondes. La marge de 10 % couvre le décalage des compteurs et la requête de plus qu'un espacement régulier peut placer dans une fenêtre d'une minute, tout en laissant 15 requêtes par minute aux autres utilisateurs de l'adresse IP.

| Compartiment | Opérations | Quota publié (requêtes/min/IP) | Intervalle par défaut |
|---|---|---:|---:|
| `global` | toutes les requêtes | 150 | 0,44 s |
| `search` | SRU | 10 | 6,67 s |
| `categories` | Categories | 10 | 6,67 s |
| `document` | notice (OAIRecord), pagination, table des matières, fascicules, ContentSearch | aucun quota propre | `global` seulement |
| `text_document` | texte brut d'un document entier (service déprécié) | 6 | 11,1 s |
| `text_view` | texte brut d'une vue | 20 | 3,33 s |
| `alto` | ALTO (`RequestDigitalElement`) | 6 | 11,1 s |
| `image_precomputed` | images précalculées (les quatre tailles partagent l'enveloppe) | 50 | 1,33 s |
| `iiif_image` | IIIF Image, transformation | 100 | 0,67 s |
| `iiif_info` | IIIF Image, `info.json` | 100 | 0,67 s |
| `iiif_manifest` | IIIF Presentation, `manifest.json` | 5 | 13,3 s |
| `iiif_alto` | IIIF Presentation, `f{vue}/alto.xml` | 5 | 13,3 s |
| `iiif_toc`, `iiif_supplementing`, `iiif_olr`, `iiif_epub`, `iiif_daisy` | autres ressources IIIF Presentation (chacune son enveloppe) | 5 | 13,3 s |

IIIF Image a en plus un plafond de volume : **15 Mo par minute**, en unités décimales (15 000 000 octets). Le SDK s'accorde 13 500 000 octets par minute glissante. Le poids d'une image n'est connu qu'après coup : le SDK compte d'avance, pour chaque image demandée, le poids de la plus lourde des huit dernières (1,5 Mo au moins), puis le remplace par le poids réel. Les images en cours de transfert sont donc comptées, quel que soit le nombre de fils. Le plafond publié ne peut être dépassé que si des images pèsent soudain bien plus que les précédentes, et de cette seule différence.

La page de la BnF ne dit pas tout. Trois choix du SDK sont donc des hypothèses prudentes, pas des règles publiées : les fenêtres d'une minute sont traitées comme **glissantes** (plus strict qu'une fenêtre fixe) ; `Retry-After` est lu en secondes ou en date HTTP ; seuls 429, 502, 503 et 504 sont tenus pour passagers.

Ces valeurs sont dans `gallica.DEFAULT_INTERVALS`. Pour une autre marge, `gallica.quotas.intervals_for(share)` et `gallica.quotas.image_bytes_for(share)` recalculent tout à partir des quotas publiés (voir plus bas). Un corpus de 300 vues avec texte et ALTO demande plus d'une heure : c'est voulu, la passerelle est partagée.

La BnF rappelle que les collectes massives relèvent d'autres dispositifs (entrepôts OAI-PMH, jeux de données, accompagnement des projets) et qu'on peut lui écrire à `api@bnf.fr`.

## Coût de chaque opération

Ce que coûte chaque opération, en requêtes et par compartiment, pour prévoir une collecte avant de la lancer. Les chiffres sont comptés hors ligne sur les réponses capturées de la passerelle ; `tests/test_request_costs.py` vérifie ce tableau.

| Opération | Requêtes | Compartiments |
|---|---:|---|
| `search(q)` | 1 | `search` 1 |
| `categories(q)` | 1 | `categories` 1 |
| `Document.metadata()` | 1 | `document` 1 |
| `Document.page_count()` | 1 | `document` 1 |
| `Document.toc()` | 1 | `document` 1 |
| `Document.search_text(q)` | 1 | `document` 1 |
| `Document.iiif_manifest()` | 1 | `iiif_manifest` 1 |
| `Periodical.issues(year)` | 1 | `document` 1 |
| `Page.text()` | 1 | `text_view` 1 |
| `Page.alto()` | 1 | `alto` 1 |
| `Page.alto()`, document sans OCR | 3 | `alto` 1, `document` 1, `text_view` 1 |
| `Page.iiif_alto()` | 1 | `iiif_alto` 1 |
| `Page.image()` | 1 | `iiif_image` 1 |
| `Page.image(region=…)`, trois régions de la même vue | 4 | `iiif_image` 3, `iiif_info` 1 |
| `Page.tiles()` | 1 | `iiif_info` 1 |
| `Page.evidence(q)` | 2 | `document` 1, `iiif_info` 1 |
| `Page.precomputed_image()` | 1 | `image_precomputed` 1 |
| `Corpus.fetch()`, notice seule | 1 | `document` 1 |
| `Corpus.fetch(alto=True, views=range(1, 11))` | 12 | `alto` 10, `document` 2 |
| `Corpus.fetch(text=True, alto=True, images=True, views=range(1, 11))` | 32 | `alto` 10, `document` 2, `iiif_image` 10, `text_view` 10 |
| `Corpus.fetch(alto=True, views=range(1, 11))`, document sans OCR | 8 | `alto` 3, `document` 2, `text_view` 3 |
| le même `fetch` relancé, rien de changé | 0 | aucune |
| le même `fetch` relancé avec `revalidate="if-changed"` | 1 | `document` 1 |

Les règles derrière ces chiffres :

- `Corpus.fetch` demande la notice de chaque document, sa pagination dès que des vues sont demandées, puis une requête par vue et par artefact (texte, ALTO, image) ; `iiif_manifest=True` ajoute une requête par document. Pour un document sans OCR, au plus six requêtes de vérification remplacent le texte et l'ALTO de ses vues (voir [`corpus.md`](corpus.md)). La reprise ne redemande pas ce qui est stocké et toujours valide.
- `search_all()` demande une page de 50 notices au plus par requête, plus une pour relire le total à la fin d'un parcours exhaustif (voir [`search.md`](search.md)).
- `Page.image(region=…)` demande la taille de l'image (`info.json`) une fois par vue, puis la garde quelques minutes ; `Page.evidence()` la redemande à chaque appel, parce qu'il vérifie l'identité de cette réponse.

La durée dépend surtout du compartiment le plus lent. Pour 100 documents de 300 vues, au rythme par défaut : l'ALTO (6 requêtes par minute publiées, 5,4 utilisées) demande environ 93 heures, près de quatre jours ; le texte par vue (20 par minute) environ 28 heures ; les images de 1000 px au moins 5 h 30 (90 par minute), davantage si elles pèsent plus de 150 ko en moyenne (13,5 Mo par minute) ; les notices et paginations, moins de deux minutes.

## Un limiteur partagé

Par défaut, tous les clients `Gallica()` d'un même processus partagent le même limiteur (`gallica.shared_rate_limiter()`), y compris entre fils d'exécution. Ouvrir plusieurs clients ou plusieurs fils ne va donc pas plus vite.

Ce limiteur par défaut ne voit pas les autres processus : lancer dix scripts en parallèle multiplierait le débit par dix. (Les commandes `gallica`, elles, partagent déjà leur espacement : voir [cli.md](cli.md).) Les quotas sont comptés par adresse IP ; pour que plusieurs processus d'une machine les partagent, donnez-leur le même fichier d'état :

```python
from gallica import Gallica, RateLimiter, Transport
from gallica.limiting import SQLiteLimiterBackend

limiter = RateLimiter(backend=SQLiteLimiterBackend("/var/tmp/gallica-limiter.sqlite"))
gallica = Gallica(transport=Transport(limiter=limiter))
```

Chaque processus ouvre son propre `SQLiteLimiterBackend` sur le même fichier (pas d'héritage par `fork`). Le fichier doit être sur un disque local : les verrous de fichiers ne sont pas fiables sur certains systèmes de fichiers réseau. Les réservations, la pause demandée par la passerelle et le budget d'octets des images sont alors communs à tous. Si l'horloge de la machine est reculée, l'état recule avec elle. Une erreur de SQLite (disque plein, fichier qui n'est pas une base) n'est pas une `GallicaError` : elle sort telle quelle (`sqlite3.Error`).

Pour des machines distinctes qui sortent par la même adresse publique, l'état peut vivre dans un serveur Redis (`pip install 'gallica-sdk[redis]'`) :

```python
import redis
from gallica.limiting import RedisLimiterBackend

limiter = RateLimiter(backend=RedisLimiterBackend(redis.Redis(host="localhost")))
```

Chaque opération est un script Lua, atomique sur le serveur, et prend l'heure du serveur (`TIME`) : les horloges des machines peuvent diverger sans fausser l'espacement. Les clés partagent l'étiquette de hachage du préfixe (`{gallica-limiter}` par défaut), donc tiennent sur un seul nœud d'un Redis Cluster ; les créneaux et les transferts expirent une heure après avoir cessé de compter.

Les trois états, en mémoire, en fichier et dans Redis, satisfont les mêmes propriétés, vérifiées par le même test (`tests/test_limiter_backends.py`) : espacement de chaque compartiment et du compartiment global, aucune requête admise pendant une pause, aucun créneau réservé pendant une pause avant sa fin, budget d'octets sur une fenêtre glissante d'une minute. Un test lance quatre processus réels sur un même état partagé (fichier SQLite, et serveur Redis dans le job `redis-backend` de la CI) et vérifie l'espacement des créneaux qu'ils ont réservés.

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
- Après un 429, tout le limiteur fait une pause, pas seulement le compartiment concerné. La pause dure **tout** le `Retry-After` demandé par la passerelle, même quand l'appelant n'attend pas (au-delà de `max_retry_wait`) : les autres requêtes du processus la respectent.
- Une requête qui attendait déjà son créneau quand la pause a commencé ne part pas pendant la pause : elle reprend un créneau après elle.
- Tant qu'il reste plus de `max_retry_wait` secondes de pause, un nouvel appel lève aussitôt `GallicaRateLimitError` (avec `retry_after` = temps restant) sans rien envoyer.
- `Corpus.fetch()` travaille pendant des heures : il attend la fin d'une pause, jusqu'à `max_pause` (une heure par défaut), puis redemande le même fichier. Au-delà, il s'arrête avec `GallicaRateLimitError` sans marquer le reste en échec ; le même appel reprend plus tard.
- Une pause dure au plus un jour, même si `Retry-After` en demande davantage ; une valeur illisible est ignorée.
- `timeout` borne chaque lecture ; `max_transfer_seconds` (600 par défaut) borne la réponse entière. Au-delà, c'est une erreur de connexion.
- Une redirection n'est suivie que vers la même ressource sur la même passerelle, et compte comme une requête pour l'espacement.
- `Retry-After: 0` ou une date passée ne font pas réessayer tout de suite : le SDK attend comme si l'en-tête manquait (1 s, puis 2, 4 et 8).
- Une réponse 500 de la passerelle n'est pas réessayée aussitôt : le plus souvent, elle signale une requête invalide ou un document sans OCR, et ne change pas en réessayant. Ce peut aussi être une panne : `Corpus` ne conclut donc jamais d'un seul 500 (voir [`corpus.md`](corpus.md)).

```python
transport = Transport(timeout=30, retries=5, max_retry_wait=120)
```

## Validation des réponses

Un statut 200 ne suffit pas. Chaque réponse est contrôlée avant d'être rendue :

- **image** : le format et les dimensions sont lus dans l'en-tête du fichier lui-même (JPEG, PNG, WebP), pas dans le `Content-Type` ; un fichier tronqué (sans marqueur de fin) est refusé ; le format doit être celui demandé et la largeur celle demandée, ou la largeur ramenée au plafond publié de 1500 px ;
- **texte brut** : une page HTML, un corps JSON ou XML d'erreur sont refusés ; un jeu de caractères déclaré est appliqué strictement ; sans déclaration, le texte est décodé en UTF-8, puis Windows-1252, jamais avec des caractères de remplacement ;
- **ALTO** : espace de noms connu (production BnF, LoC v2 à v4), une seule page de dimensions positives, identifiants uniques, boîtes de mots positives et dans la page, `WC` entre 0 et 1 ;
- **données structurées** : canvases IIIF v3 avec `id` et taille (ou durée) positives, boîtes ContentSearch dans la page et scores finis, `nqamoyen` entre 0 et 100, ordres de pagination 1, 2, 3… sans répétition (sinon les numéros de page sont écartés et l'anomalie est dite) ;
- **identité** : les identifiants que porte la réponse sont comparés à la demande ; une réponse sur une autre ressource lève `GallicaIdentityError`, et le mode strict refuse aussi une réponse invérifiable (voir [`identite.md`](identite.md)).

Une page de blocage anti-robot lève `GallicaBlockedError` ; une autre réponse inattendue lève `GallicaResponseError`. Une réponse de plus de 64 Mio (`max_response_bytes`) est refusée.

Le texte brut (`.texteBrut`) est du texte simple où `<br/>` marque les fins de ligne ; le SDK le convertit en texte ordinaire.

## Ce que mesure le réseau public

Le workflow `mesures` (à la main ou chaque mois, depuis GitHub Actions) compare la passerelle à sa documentation publique en une vingtaine de requêtes espacées. Relevé du 9 décembre 2026, sur la vue 10 de `bpt6k5738219s` (1252 × 2103) :

- `max` et `pct:100` rendent 626 × 1051 : la moitié de chaque côté, **arrondie à l'entier inférieur** (2103 / 2 = 1051,5) ; c'est le `max` = `pct:50` publié ;
- une hauteur demandée au-delà de 1500 px (`,2103`) est ramenée à 1500 (893 × 1500) ; une largeur native (`1252,`) est servie telle quelle, en 1252 × 2103, alors que la hauteur dépasse 1500 px : le plafond observé porte sur la dimension demandée. Le SDK s'en tient au plafond publié, de 1500 px **par côté** ;
- `info.json` déclare `maxWidth` 1252, `maxHeight` 2103 et `maxArea` 2 632 956 : les dimensions natives, sans les plafonds publiés ;
- les images précalculées mesurent 114 × 192 (`thumbnail`), 228 × 414 (`lowres`), 457 × 798 (`medres`) et 914 × 1566 (`highres`) pour cette vue : elles ne suivent pas exactement ses proportions, et `highres` dépasse 1500 px ;
- Pagination ne renvoie ni `ETag` ni `Last-Modified` : aucun moyen de savoir sans la relire si une réponse a changé ;
- SRU : `recordPosition` commence à 0 dans chaque page (contrairement à SRU 1.2), `nextRecordPosition` est absolu ; avec `collapsing=true`, `numberOfRecords` compte les notices regroupées (311) et `numberOfRecordsDecollapser` toutes (377).

Ces faits sont des observations, pas des garanties : le rapport mensuel dira s'ils changent.

## Ce que le SDK ne fait pas

- pas de parallélisme ;
- pas de téléchargement implicite de toutes les vues (`views="all"` doit être demandé) ;
- pas de garantie que ces intervalles suffiront toujours : en cas de 429 répétés, augmentez-les.
