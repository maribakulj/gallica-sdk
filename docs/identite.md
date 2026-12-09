# Identité des réponses

Une réponse 200 ne prouve pas qu'elle porte sur ce qui a été demandé. Les réponses de la passerelle contiennent leurs propres identifiants ; le SDK les compare à la demande et rend le résultat dans le champ `identity` des objets renvoyés (`IdentityEvidence`, module `gallica.identity`).

| Statut | Sens | Conséquence |
|---|---|---|
| `verified` | la réponse nomme la ressource demandée | acceptée |
| `unverifiable` | la réponse ne contient rien de comparable | acceptée et signalée ; **refusée en mode strict** |
| `contradicted` | la réponse nomme une autre ressource | toujours refusée : `GallicaIdentityError` |

`identity.signals` liste les identifiants comparés, par exemple `("idUPN=bpt6k5738219s",)`.

## Ce qui est comparé

| Réponse | Identifiants lus |
|---|---|
| Notice (OAIRecord) | `header/identifier` (`oai:bnf.fr:gallica/ark:/12148/…`) et les ARK de `dc:identifier` |
| Pagination | `structure/idUPN` : le nom de l'ARK (ou la forme `NUMM-<numéro>`) |
| ALTO (`RequestDigitalElement` et `alto.xml`) | `alto/@ID` (`alto.<numéro de l'ARK>`), `fileName` (`000000NN.tif`), `Page/@ID` (`PAG_000000NN`). `Page/@PHYSICAL_IMG_NR` n'est pas le numéro de vue et n'est jamais utilisé |
| `info.json` | `id`, qui se termine par `ark:/12148/<ark>/f<vue>` |
| Manifeste IIIF | `id` du manifeste et de chaque canvas |
| ContentSearch (positions) | `p_id` de chaque résultat (`PAG_<vue>`) |
| Fascicules (Issues) | `@parentArk` (`<ark>/date`) et `@date` |
| Texte brut, images | aucun identifiant : le texte est invérifiable par nature ; une image est contrôlée par son format et ses dimensions |

Pour un travail scientifique, préférez le texte de l'ALTO au texte brut : il est identifiable, localisé sur la page et daté (`processingDateTime`).

## Mode strict

```python
from gallica import Gallica, GallicaIdentityError

with Gallica(strict=True) as gallica:
    try:
        notice = gallica.document("bpt6k5738219s").metadata()
    except GallicaIdentityError as error:
        print(error.evidence.status, error.evidence.signals)
```

En mode strict, une réponse qui ne dit pas de quelle ressource elle parle est refusée, sauf pour le texte brut et les images, invérifiables par nature.
