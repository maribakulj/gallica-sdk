# Journalisation et identification

## User-Agent

Chaque requête porte `gallica-sdk/<version> (+https://github.com/maribakulj/gallica-sdk)`. Un projet peut y ajouter son propre identifiant, qui permet à la BnF de rattacher le trafic à une application :

```python
gallica = Gallica(application="corpus-presse/0.3")
# ou, avec un transport configuré :
gallica = Gallica(transport=Transport(application="corpus-presse/0.3", retries=5))
```

L'identifiant compte de 1 à 100 caractères ASCII imprimables. Ne mettez pas d'adresse électronique ni de donnée personnelle : l'en-tête accompagne chaque requête.

## Journal

Le SDK écrit dans le logger standard `gallica` et n'installe aucun gestionnaire (seulement `logging.NullHandler`) : rien ne s'affiche tant que l'application ne le demande pas. Le SDK n'envoie aucune télémétrie.

| Niveau | Événement (`gallica_event`) | Quand |
|---|---|---|
| `DEBUG` | `response` | chaque réponse reçue, réussie ou non |
| `WARNING` | `pause` | un corpus attend la fin d'une pause demandée par la passerelle |
| `WARNING` | `retry` | une requête va être retentée (connexion, 429, 502, 503, 504) |

Les erreurs définitives ne sont pas journalisées : elles sont levées (voir [errors.md](errors.md)).

Chaque enregistrement porte des champs structurés, préfixés `gallica_` : `event`, `url`, `bucket` (le compartiment de quota, voir [quotas.md](quotas.md)), `status`, `bytes`, `seconds`, `attempt` pour une réponse ; `delay` pour une nouvelle tentative. Ils permettent de compter la consommation par opération, comme le recommandent les conditions d'utilisation publiées sur api.bnf.fr.

```python
import logging

logging.basicConfig()
logging.getLogger("gallica").setLevel(logging.DEBUG)
```

Pour une sortie JSON (une ligne par événement) :

```python
import logging
from gallica.logs import JsonFormatter

handler = logging.StreamHandler()
handler.setFormatter(JsonFormatter())
logger = logging.getLogger("gallica")
logger.addHandler(handler)
logger.setLevel(logging.DEBUG)
# {"attempt": 1, "bucket": "document", "bytes": 3230, "event": "response", "level": "DEBUG", …}
```

Quand le niveau `DEBUG` n'est pas actif, les réponses ne coûtent aucun formatage.
