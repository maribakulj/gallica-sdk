# Périodiques

`Gallica.periodical()` formalise uniquement les comportements spécifiques dont le SDK a un contrat validé. Le principal est la résolution d'un numéro à partir d'une date via le service `Issues`.

## Résoudre un numéro daté

```python
from datetime import date
from gallica import Gallica

with Gallica() as gallica:
    issue = gallica.periodical("cb32798952c").issue(date(1937, 3, 25))

if issue is not None:
    print(issue.ark)
    print(issue.metadata().record.title)
```

Le résultat est un `Document` normal. Une fois le numéro résolu, les mêmes primitives documentaires sont disponibles : métadonnées, texte, pages, ALTO et IIIF.

## Absence de résultat

`Periodical.issue()` retourne `None` si aucun numéro ne correspond, un Document si exactement un numéro distinct correspond, et lève `GallicaResponseError` si plusieurs numéros correspondent. Le choix du premier numéro serait une perte d'information.

## Pourquoi pas un énorme modèle Periodical ?

Le SDK n'invente pas une hiérarchie complète de volumes, fascicules, suppléments et séries tant qu'un cas d'usage et un contrat Gallica précis ne la justifient pas. Une abstraction plus riche pourra être ajoutée lorsque les usages réels le demanderont.

## Énumération des numéros rapportés

```python
with Gallica() as gallica:
    journal = gallica.periodical('cb32798952c')
    for issue in journal.issues_on(date(1937, 3, 25)):
        print(issue.ark)
    for when, issue in journal.issues(1937):
        print(when, issue.ark)
```

Chaque appel utilise une réponse annuelle Issues, conserve l'ordre de service et déduplique uniquement les paires date/ARK identiques. Les jours invalides (y compris les jours hors de l'année) ou les entrées sans ARK sont des erreurs, pas des absences. Le SDK ne garantit pas l'exhaustivité des collections réelles ; la multiplicité et la validation sont testées hors réseau, la preuve live historique porte sur le service Issues daté.
