# CLI

La commande `gallica` est installée avec le paquet. Elle écrit du JSON sur la sortie standard ; `--pretty`, placé avant la commande (`gallica --pretty metadata ...`), l'indente.

```bash
gallica capabilities                      # description des opérations, sans requête
gallica search 'gallica all "Verdun"' --limit 5
gallica categories 'gallica all "Verdun"'
gallica metadata bpt6k5738219s
gallica page-count bpt6k5738219s
gallica pagination bpt6k5738219s
gallica toc bpt6k5738219s
gallica iiif-manifest btv1b8427279v
gallica iiif-info bpt6k5738219s 10
```

`gallica --version` affiche la version installée. Les commandes réseau passent par le même client que l'API Python, avec le même espacement des requêtes. Une erreur du service est écrite sur la sortie d'erreur (`gallica: GallicaNotFoundError: …`) et la commande renvoie le code 1. Un argument invalide (option inconnue, ARK mal formé) renvoie le code 2.
