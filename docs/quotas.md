# Quotas et comportement réseau

Les services publics Gallica n'ont pas tous les mêmes contraintes. Le SDK centralise le pacing et les retries dans son transport. Les limites du fournisseur et la politique locale du client sont deux choses distinctes.

## Politique locale par défaut

Les intervalles suivants constituent une politique conservatrice du SDK, et non une publication de nouveaux quotas BnF. La [documentation publique de la BnF](https://api.bnf.fr/fr/node/232) indique encore notamment 5 appels/minute pour `.texteBrut` et les images IIIF HD.

| Dimension | Requêtes concernées | Intervalle minimal |
|---|---|---:|
| `global` | Toutes les réservations du transport | 1 s |
| `search` | SRU et Categories | 6,1 s |
| `document` | Services documentaires et RequestDigitalElement | 10,1 s |
| `iiif-presentation` | Manifestes IIIF | 12,5 s |
| `text` | `.texteBrut` | 12,5 s |
| `iiif_hd` | Images IIIF de largeur supérieure à 1000 px | 12,5 s |
| `iiif-image` | Informations et images IIIF | Pas d'intervalle supplémentaire par défaut |

Toutes les dimensions applicables sont cumulées : le prochain départ est autorisé lorsque chacune est satisfaite. Une tentative de retry réserve elle aussi un créneau. Le limiteur utilise une horloge monotone et des réservations synchronisées entre instances de transport au sein du même processus.

Les intervalles ne garantissent pas le respect d'un quota partagé par adresse IP entre processus, machines ou autres logiciels. Ils s'appliquent aux réservations avant les appels HTTP, non à chaque redirection interne de httpx. Le SDK ne promet pas de contrôler les instants exacts d'arrivée des requêtes côté serveur. Le transport applique aussi les protections volumétriques locales décrites ci-dessous.

## Configuration avancée

Le transport par défaut partage un limiteur local à l'interpréteur Python. Pour une politique adaptée à un environnement autorisé, utiliser un seul limiteur partagé entre tous les clients concernés :

```python
from gallica import Gallica
from gallica.transport import RequestLimiter, Transport

limiter = RequestLimiter(intervals={
    "global": 1.0,
    "search": 6.1,
    "document": 10.1,
    "iiif-presentation": 12.5,
    "text": 12.5,
    "iiif_hd": 12.5,
})

with Gallica(transport=Transport(limiter=limiter)) as gallica:
    results = gallica.search('gallica all "Verdun"')
```

Une politique personnalisée remplace la politique par défaut ; elle doit contenir toutes les dimensions requises. Une valeur d'intervalle nulle ne crée pas de restriction supplémentaire. L'ancien paramètre `Transport(intervals=...)` conserve son comportement par instance et par bucket pour les usages historiques et les tests hors réseau. Il ne faut pas l'utiliser pour contourner les limites du fournisseur. Les deux modes ne peuvent pas être combinés.

## Volumes téléchargés

Par défaut, le limiteur partagé comptabilise les octets du corps des réponses finales IIIF Image (images et info.json) sur une fenêtre glissante de 60 secondes. Les tentatives IIIF utilisant le même limiteur sont sérialisées. La taille est enregistrée à la fin de chaque tentative, y compris si une lecture échoue ; le compteur utilise les octets téléchargés rapportés par httpx, ou la taille du contenu déjà tamponné si le transport ne fournit pas de compteur. Lorsque le volume atteint 10 000 000 octets, le départ de la prochaine tentative IIIF attend l'expiration des événements nécessaires.

Ce seuil est une politique d'admission conservatrice configurable via `RequestLimiter(image_window_bytes=...)`, pas une garantie de conformité à un quota BnF de 10 Mo/min. Une réponse de taille inconnue peut faire franchir le seuil avant que sa taille soit connue. Les octets de protocoles, les redirections internes, les autres processus et les données déjà mises en tampon par les couches réseau ne sont pas contrôlés. Le mode historique `Transport(intervals=...)` ne participe pas à cette fenêtre.

Indépendamment, `Transport(max_response_bytes=...)` plafonne par défaut à 64 Mio la taille du corps de réponse finale accepté par le SDK. Le transport vérifie les Content-Length numériques et lit progressivement les corps ; il rejette les succès dont le contenu décodé ou les octets rapportés excèdent la limite. Les corps d'erreur surdimensionnés sont abandonnés avec le marqueur `gallica_body_discarded` dans les extensions httpx, mais le statut HTTP et les en-têtes sont conservés pour respecter notamment les 429. Les réponses ordinaires gardent leurs en-têtes et leur contenu décodé sans double décompression.

Cette protection borne la quantité de contenu accepté, pas la mémoire totale du processus ni la taille d'un bloc décompressé alloué temporairement par httpx. Elle ne constitue pas un limiteur instantané du débit serveur. La [documentation publique BnF](https://api.bnf.fr/fr/node/232) mentionne aussi une limite de bande passante IIIF HD de 832 Ko/s ; le SDK ne mesure pas ce débit côté serveur.

## Retries et refus d'accès

Le transport réessaie les statuts 429, 500, 502, 503 et 504, ainsi que les erreurs de transport httpx, dans la limite de 3 retries par défaut (maximum configurable : 10). Les autres statuts, dont 403, ne déclenchent pas de retry.

`Retry-After` est interprété en secondes ou comme date HTTP. En l'absence de délai exploitable, le backoff exponentiel vaut au plus 8 secondes. Le budget d'attente par retry est de 60 secondes par défaut, configurable avec `max_retry_wait`. Si un délai valide dépasse ce budget, l'erreur HTTP est remontée sans raccourcir le délai demandé par le serveur. Un délai positif non fini est refusé.

Un 429 avec délai fini propage un cooldown à toutes les instances utilisant le même limiteur, même si le client n'a plus de retry disponible. Si ce cooldown est trop long pour le budget du prochain client, celui-ci reçoit une `GallicaError` locale sans lancer de requête. Ce budget concerne les délais de retry/cooldown, pas une échéance globale de téléchargement ou de campagne.

## Images et corpus

`page.image(width=1000)` conserve son défaut de 1000 px. Une largeur supérieure reste classée dans le bucket HD. `Corpus.fetch()` réutilise les mêmes primitives réseau, sans parallélisme caché ni mode toutes pages implicite.

## Validation et preuves

HTTP 200 ne garantit pas la validité d'une représentation. Les parseurs vérifient la structure minimale, et `.texteBrut` peut légitimement contenir du HTML. Une réponse de challenge n'est pas assimilée à du texte OCR.

Les refus HTTP 403 et 429 ne constituent pas une preuve d'absence documentaire. Consulter les observations datées et leur périmètre avant de conclure à l'accessibilité actuelle d'un service.
