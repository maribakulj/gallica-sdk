# Premiers pas

## Installation

```bash
pip install "git+https://github.com/maribakulj/gallica-sdk"
```

La bibliothèque n'est pas encore publiée sur PyPI : `pip install gallica-sdk` ne marchera qu'à partir de sa première version publiée. D'ici là, remplacez `gallica-sdk[…]` par `gallica-sdk[…] @ git+https://github.com/maribakulj/gallica-sdk` dans les commandes de cette documentation.

Python 3.11 ou plus récent. Aucune clé ni compte : la passerelle d'API de la BnF est anonyme.

## Un client

```python
from gallica import Gallica

with Gallica() as gallica:
    ...
```

Le bloc `with` ferme la connexion à la fin. Sans `with`, appelez `gallica.close()`. Un même client peut servir pour tout un script.

## Un document

```python
with Gallica() as gallica:
    document = gallica.document("ark:/12148/bpt6k5738219s")
    metadata = document.metadata()

    print(metadata.record.title)
    print(metadata.record.values("creator"))
    print(document.page_count())
```

`gallica.document()` ne fait aucune requête : il vérifie l'ARK et renvoie un objet léger. Les requêtes partent avec `metadata()`, `page_count()`, `text()`, etc.

Les champs Dublin Core peuvent avoir plusieurs valeurs : `record.values("creator")` les renvoie toutes, `record.first("creator")` la première. Les noms des champs sont ceux du Dublin Core sans préfixe : `title`, `creator`, `date`, `type`, `language`, `identifier`...

## Une recherche

```python
with Gallica() as gallica:
    results = gallica.search('dc.title all "Etretat"', maximum_records=10)

print(results.total)
for record in results:
    print(record.ark, record.title, record.first("date"))
```

La requête est en CQL (voir [`search.md`](search.md)). Pour parcourir tous les résultats : `gallica.search_all(query, limit=200)`.

## Une page

```python
with Gallica() as gallica:
    page = gallica.document("bpt6k5738219s").page(10)
    text = page.text()
    alto = page.alto()
    image = page.image(width=1000)
```

Les vues sont numérotées à partir de 1, comme `f10` dans les URL Gallica.

## Un corpus

```python
with Gallica() as gallica:
    report = gallica.corpus(["bpt6k5738219s"]).fetch(
        "./corpus",
        text=True,
        views=[10, 11, 12],
    )

for item in report.failures:
    print(item.ark, item.error)
```

Relancer la même commande reprend là où elle s'était arrêtée, sans retélécharger ce qui est déjà sur le disque (voir [`corpus.md`](corpus.md)).

## Patience

Le SDK espace ses requêtes (voir [`quotas.md`](quotas.md)) : un peu plus de deux requêtes par seconde au plus, une recherche toutes les 6,7 s, un ALTO toutes les 11,1 s, soit 90 % des quotas publiés par la BnF. Un script qui semble « attendre » respecte simplement la passerelle.

## Suite

- [`search.md`](search.md) : recherche et catégories ;
- [`documents.md`](documents.md) : texte, ALTO, IIIF ;
- [`periodicals.md`](periodicals.md) : périodiques ;
- [`corpus.md`](corpus.md) : corpus et reprise ;
- [`errors.md`](errors.md) : erreurs ;
- [`quotas.md`](quotas.md) : espacement des requêtes.
