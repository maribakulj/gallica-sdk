# Identité des réponses

Une réponse 200 ne prouve pas qu'elle porte sur ce qui a été demandé. Les réponses de la passerelle contiennent leurs propres identifiants ; le SDK les compare à la demande et rend le résultat dans le champ `identity` des objets renvoyés (`IdentityEvidence`, module `gallica.identity`).

| Statut | Sens | Conséquence |
|---|---|---|
| `verified` | la réponse donne l'ARK complet du document et, si une vue ou une année était demandée, la nomme aussi | acceptée |
| `partial` | elle n'en nomme qu'une partie : le numéro contenu dans l'ARK, ou la vue sans le document. Un autre document pourrait porter les mêmes marques | acceptée et signalée |
| `unverifiable` | la réponse ne contient rien de comparable | acceptée et signalée ; **refusée en mode strict** (pour un corpus, à la réception seulement : voir [corpus.md](corpus.md#reprise)) |
| `contradicted` | la réponse nomme une autre ressource | toujours refusée : `GallicaIdentityError` |

`identity.signals` liste les identifiants comparés, par exemple `("idUPN=bpt6k5738219s",)`. `identity.scopes` dit ce qu'ils prouvent : `document` (l'ARK complet), `document-number` (son numéro seul : `bpt6k5738219s` et `btv1b5738219z` ont le même), `part` (la vue ou l'année demandée).

Ce contrôle détecte une réponse qui se contredit. Il ne prouve pas que le contenu est juste : une notice `verified` peut être erronée, et un ALTO `partial` est presque toujours le bon.

## Ce qui est comparé

| Réponse | Identifiants lus | Meilleur statut |
|---|---|---|
| Notice (OAIRecord) | `header/identifier` (`oai:bnf.fr:gallica/ark:/12148/…`) et les ARK de `dc:identifier` | `verified` |
| Pagination | `structure/idUPN` : le nom de l'ARK (ou la forme `NUMM-<numéro>`) | `verified` (`partial` pour `NUMM`) |
| ALTO (`RequestDigitalElement` et `alto.xml`) | `alto/@ID` (`alto.<numéro de l'ARK>`), `fileName` (`000000NN.tif`), `Page/@ID` (`PAG_000000NN`). `Page/@PHYSICAL_IMG_NR` n'est pas le numéro de vue et n'est jamais utilisé | `partial` : numéro et vue |
| `info.json` | `id`, qui se termine par `ark:/12148/<ark>/f<vue>` | `verified` |
| Manifeste IIIF | `id` du manifeste et de chaque canvas | `verified` |
| Table des matières (TEI) | `text/@id` (`tdm.<numéro>`) et cible des renvois | `partial` : numéro |
| ContentSearch (positions) | `p_id` de chaque résultat (`PAG_<vue>`) | `partial` : vue |
| Occurrence localisée (`Page.evidence`) | ContentSearch et `info.json` | `partial` : la moins prouvée des deux réponses |
| Fascicules (Issues) | `@parentArk` (`<ark>/date`) et `@date` | `verified` |
| Texte brut, images | aucun identifiant : le texte est invérifiable par nature ; une image est contrôlée par son format et ses dimensions | `unverifiable` |

Pour un travail scientifique, préférez le texte de l'ALTO au texte brut : il porte le numéro du document et celui de la vue, il est localisé sur la page et daté (`processingDateTime`).

## Garder la réponse avec la valeur

`page.text()`, `page.alto()` et `page.image()` rendent la valeur seule. Les méthodes `fetch_text()`, `fetch_alto()`, `fetch_image()`, `fetch_metadata()`, `fetch_pagination()` et `fetch_iiif_manifest()` rendent un `Fetched` : la même valeur, avec de quoi la citer, la contrôler et la recalculer.

```python
from gallica import Gallica

with Gallica() as gallica:
    result = gallica.document("bpt6k5738219s").page(10).fetch_alto()

result.value             # l'ALTO, prêt à lire
result.content           # les octets exactement comme reçus
result.sha256            # leur empreinte
result.url               # l'adresse qui a répondu
result.retrieved_at      # l'instant de réception (UTC)
result.identity.status   # partial
result.transformation    # ce qui sépare value de content ; None si rien
```

Pour un texte, `encoding` donne l'encodage utilisé et `encoding_declared` dit s'il était déclaré par la réponse ou déduit. Parmi les en-têtes, seuls `Content-Type`, `ETag` et `Last-Modified` sont gardés.

## Mode strict

```python
from gallica import Gallica, GallicaIdentityError

with Gallica(strict=True) as gallica:
    try:
        notice = gallica.document("bpt6k5738219s").metadata()
    except GallicaIdentityError as error:
        print(error.evidence.status, error.evidence.signals)
```

En mode strict, une réponse `unverifiable` est refusée quand elle aurait dû nommer la ressource :

| Opération | Effet du mode strict |
|---|---|
| notice, pagination, table TEI, manifeste, `info.json`, ALTO, fascicules, ContentSearch avec `page=` | refusée si elle ne nomme rien (`partial` est accepté) |
| ContentSearch sans résultat | acceptée : rien trouvé, donc rien à identifier |
| ContentSearch sans `page=`, table HTML, texte brut, images | aucun effet : ces réponses ne nomment jamais le document |
| recherche SRU | refusée si une notice se contredit (sinon cette notice est rendue sans ARK, avec `problem`) |
| catégories | aucun effet : elles ne portent pas sur un document |
