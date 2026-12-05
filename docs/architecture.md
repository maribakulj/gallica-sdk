# Architecture

## Mission

`gallica-sdk` est un client Python typé pour Gallica. Toutes les requêtes passent par la passerelle officielle d'API de la BnF (`https://openapi.bnf.fr`). Le site `gallica.bnf.fr` n'est pas utilisé pour l'accès programmatique.

## Principes

1. Un seul chemin réseau : la passerelle, via un transport partagé qui espace les requêtes et réessaie les erreurs passagères.
2. Pas d'abstraction sans cas d'usage démontré ; les objets restent simples et typés.
3. Pas d'effet de bord implicite : les méthodes renvoient des valeurs ; l'écriture sur disque est explicite (`Corpus.fetch`, `SearchResults.write_jsonl`).
4. Pas de faux succès : une réponse inattendue, incomplète ou d'un autre document lève une erreur typée.
5. La réponse d'origine reste disponible (`raw_xml`, `raw_json`) quand le modèle typé ne suffit pas.
6. La description des opérations (`capabilities()`) est lue dans le code et ne peut pas dériver.

## Organisation

```text
        humain / notebook / pipeline / agent
                        |
                    Gallica()  ── capabilities()
          ______________|______________________
         |          |           |              |
      search    Document    Periodical       Corpus
                    |                     fichiers + journal
                   Page
                    |
       texte / ALTO / IIIF / images précalculées
                    |
        Routes (adresses) + Transport (espacement, nouvelles tentatives, erreurs typées)
                    |
          passerelle d'API BnF (openapi.bnf.fr)
```

- `routes.py` construit les adresses de chaque service de la passerelle.
- `transport.py` espace les requêtes par service (avec un budget d'octets pour les images IIIF), réessaie les erreurs de connexion et les statuts 429, 502, 503 et 504, et convertit toute erreur en sous-classe de `GallicaError`.
- `parsing.py` valide et convertit les réponses ; `models.py` définit les objets renvoyés.
- `corpus.py` ajoute ce qu'exige un traitement long : écriture atomique, journal, reprise vérifiée, verrou de répertoire, erreurs isolées par artefact.

## Non-objectifs

Serveur web, interface graphique, cache distribué, framework de plugins, compatibilité avec les anciens wrappers Gallica, parallélisme qui contournerait l'espacement des requêtes.

## Validation

- tests hors ligne, dont des tests qui rejouent de vraies réponses de la passerelle (`tests/fixtures/gateway`) ;
- typage strict (mypy) et lint (ruff) ;
- tests sur Python 3.11 à 3.14 sous Linux, et tests du corpus, du transport et de la CLI sous macOS et Windows ;
- construction du wheel et du sdist, installation dans des environnements neufs ;
- tests en direct contre la passerelle (`pytest -m live`), dans un workflow séparé.
