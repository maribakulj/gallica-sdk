# Périodiques

Un périodique est identifié par l'ARK de son titre (`cb...`), pas par celui d'un numéro. Le service `Issues` de la passerelle liste les années disponibles puis les numéros d'une année ; chaque numéro est un `Document` ordinaire.

```python
from datetime import date
from gallica import Gallica

with Gallica() as gallica:
    periodical = gallica.periodical("cb344551004")

    years = periodical.years()                 # (1839, 1840)
    issues = periodical.issues(1840)           # ((date, Document), ...) dans l'ordre du service

    for day, issue in issues[:3]:
        print(day, issue.ark)

    editions = periodical.issues_on(date(1840, 1, 2))   # tous les numéros de ce jour
    issue = periodical.issue(date(1840, 1, 2))          # le numéro de ce jour, ou None
```

`issues_on()` et `issue()` acceptent une `date` ou un `datetime` (seul le jour compte, un `Timestamp` pandas convient aussi). `issues()`, `issues_on()` et `issue()` demandent la liste de l'année concernée une seule fois par client : la liste est gardée en mémoire (64 années au plus).

## Plusieurs numéros le même jour

Certains journaux ont plusieurs éditions par jour (matin, soir, supplément). `issue(day)` lève alors `GallicaError` plutôt que d'en choisir un au hasard : utilisez `issues_on(day)`, qui renvoie tous les numéros de ce jour.

## Aucun numéro

`issue(day)` renvoie `None` et `issues_on(day)` un tuple vide si aucun numéro n'a paru ce jour-là. `issues(year)` renvoie un tuple vide pour une année sans numéro.

## Ensuite

Un numéro est un `Document` : métadonnées, texte, pages, ALTO et IIIF s'utilisent comme pour un livre (voir [`documents.md`](documents.md)), et une liste de numéros se télécharge avec `Corpus` (voir [`corpus.md`](corpus.md)).

```python
with Gallica() as gallica:
    issues = gallica.periodical("cb344551004").issues(1840)
    report = gallica.corpus([issue.ark for _, issue in issues]).fetch("./journal-1840")
```
