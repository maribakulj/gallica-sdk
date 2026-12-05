# Utilisation par des agents

`gallica-sdk` n'embarque pas de modèle génératif. Il offre une surface Python typée et une description machine-readable de cette surface, pour qu'un agent sache ce qui est possible sans reconstruire les adresses de la passerelle.

## Découvrir les opérations

```python
from gallica import capabilities

for capability in capabilities():
    print(capability["id"], capability["call"], capability["services"])
    print("  ", [p["name"] for p in capability["parameters"]], capability["constraints"])
```

Ou, sans écrire de code : `gallica capabilities --pretty`.

Chaque entrée donne :

- `call` : la méthode (`Document.metadata`, `Page.alto`…) ;
- `parameters` et `returns` : lus dans la signature du code, donc toujours à jour ;
- `services` : les chemins de la passerelle appelés (vide pour une opération locale) ;
- `constraints` : les règles d'usage (bornes, comportement en cas d'absence, quotas).

## Recettes

`agent/recipes.json` décrit des enchaînements courants (recherche puis corpus, texte d'un numéro de périodique, localisation d'un mot sur une page). Un test vérifie que chaque recette ne cite que des opérations existantes.

## Règles pour un agent

- Passer par un seul client `Gallica` : l'espacement des requêtes est partagé par tout le processus.
- Préférer `Page.text` (par vue) à `Document.text`, marqué obsolète par le fournisseur.
- Pour un corpus, donner `views` explicitement ou `"all"` en connaissance du volume.
- Traiter les erreurs par type : `GallicaNotFoundError`, `GallicaAccessError`, `GallicaRateLimitError`, `GallicaQueryError`… ; `retryable` indique si une nouvelle tentative a un sens.
