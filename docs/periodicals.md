# Périodiques

Un périodique est identifié par l'ARK de son titre (`cb...`), pas par celui d'un numéro. Le service `Issues` de la passerelle liste les années disponibles puis les numéros d'une année ; chaque numéro donne accès à un `Document` ordinaire.

```python
from datetime import date
from gallica import Gallica

with Gallica() as gallica:
    periodical = gallica.periodical("cb344551004")

    years = periodical.years()                 # (1839, 1840)
    issues = periodical.issues(1840)           # des Issue, dans l'ordre du service

    for issue in issues[:3]:
        print(issue.label, issue.date, issue.ark)       # 02 janvier 1840 1840-01-02 bpt6k269235v

    editions = periodical.issues_on(date(1840, 1, 2))   # tous les numéros de ce jour
    issue = periodical.issue(date(1840, 1, 2))          # le numéro de ce jour, ou None
    if issue is not None:
        print(issue.document.page(1).text())
```

`issues_on()` et `issue()` acceptent une `date` ou un `datetime` (seul le jour compte, un `Timestamp` pandas convient aussi). La liste d'une année est gardée en mémoire dix minutes (64 années au plus).

## Dates approchées

Le service donne toujours un jour de l'année, et répond « jour 1 » quand il ne connaît que l'année : un almanach de 1925 y figure comme un numéro du 1er janvier (observé en décembre 2026). Seul le libellé fait la différence. Le SDK le lit :

| Libellé | `precision` | `date` |
|---|---|---|
| `02 janvier 1840` | `day` | `date(1840, 1, 2)` |
| `janvier 1840` (forme non observée) | `month` | `None` |
| `1925` | `year` | `None` |
| autre | `unknown` | `None` |

Quand le libellé donne un jour et que le service en donne un autre, le SDK ne choisit pas : `date` vaut `None`, `precision` vaut `unknown` et `Issue.problem` dit le désaccord (aucun cas observé ; en mode `strict`, c'est une erreur). `issue()` et `issues_on()` lèvent alors `GallicaResponseError` s'ils ne trouvent rien pour le jour demandé, plutôt que d'affirmer qu'aucun numéro n'a paru.

`issues_on()` et `issue()` ne cherchent que parmi les numéros datés au jour. Les autres sont dans `issues(year)`.

## Tous les numéros

```python
with Gallica() as gallica:
    everything = gallica.periodical("cb344551004").all_issues()
print(len(everything), everything.announced, everything.complete)   # 191 191 True
```

Une requête pour les années, puis une par année. `complete` compare le nombre de numéros obtenus au total que le service annonce (`totalIssues`). Il ne dit rien des numéros que Gallica n'a pas numérisés.

## Plusieurs numéros le même jour

Certains journaux ont plusieurs éditions par jour (matin, soir, supplément). `issue(day)` lève alors `GallicaAmbiguousIssueError` plutôt que d'en choisir un au hasard : utilisez `issues_on(day)`, qui renvoie tous les numéros de ce jour.

## Aucun numéro

`issue(day)` renvoie `None` et `issues_on(day)` un tuple vide si aucun numéro n'a paru ce jour-là. `issues(year)` renvoie un tuple vide pour une année sans numéro.

## Ensuite

`issue.document` est un `Document` : métadonnées, texte, pages, ALTO et IIIF s'utilisent comme pour un livre (voir [`documents.md`](documents.md)), et une liste de numéros se télécharge avec `Corpus` (voir [`corpus.md`](corpus.md)).

```python
with Gallica() as gallica:
    issues = gallica.periodical("cb344551004").issues(1840)
    report = gallica.corpus(issues).fetch("./journal-1840")
```
