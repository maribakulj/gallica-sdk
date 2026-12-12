# Architecture

## Mission

`gallica-sdk` est un client Python typé pour Gallica. Toutes les requêtes passent par la passerelle officielle d'API de la BnF (`https://openapi.bnf.fr`). Le site `gallica.bnf.fr` n'est pas utilisé pour l'accès programmatique.

## Principes

1. Un seul chemin réseau : la passerelle, via un transport partagé qui espace les requêtes et réessaie les erreurs passagères.
2. Pas d'abstraction sans cas d'usage démontré ; les objets restent simples et typés.
3. Pas d'effet de bord implicite : les méthodes renvoient des valeurs ; l'écriture sur disque est explicite (`Corpus.fetch`, `SearchResults.write_jsonl`, les exports). Seule la ligne de commande garde un fichier à elle, pour partager l'espacement entre ses appels (voir [cli.md](cli.md)).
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

- `routes.py` est la seule source de la disposition de la passerelle : chemins de chaque service (`PATHS`), permaliens `gallica.bnf.fr` et adresses du catalogue. Un test refuse ces adresses ailleurs dans le code.
- `transport.py` espace les requêtes par service (avec un budget d'octets pour les images IIIF), réessaie les erreurs de connexion et les statuts 429, 502, 503 et 504, et convertit toute erreur en sous-classe de `GallicaError`.
- `parsing.py` valide et convertit les réponses ; `models.py` définit les objets renvoyés.
- `corpus.py` ajoute ce qu'exige un traitement long : écriture atomique, journal, reprise vérifiée, verrou de répertoire, erreurs isolées par artefact ; `export.py` en tire une table CSV ou un paquet BagIt et RO-Crate.
- `limiting.py` garde l'état partagé de l'espacement : mémoire, fichier SQLite ou Redis.

### Couches

Les dépendances entre modules sont des contrats, vérifiés en CI par `lint-imports` (configuration `[tool.importlinter]` de `pyproject.toml`) :

| Contrat | Modules | Ne dépendent pas de |
|---|---|---|
| Couches pures | `formats`, `identity`, `geometry`, `ids`, `ark`, `models`, `parsing`, `search`, `quotas`, `limiting`, `routes`, `schema`, `exceptions`, `logs` | `httpx`, `transport`, `client`, `document`, `periodical`, `corpus`, `agent`, `cli` |
| Lecteurs de formats | `formats` | aucun autre module du paquet |
| Transport | `transport` | modèles, formats, identité, client et au-dessus |
| Ligne de commande | tout le reste | `cli` |

Les couches pures se testent sans réseau ni faux client ; ce sont elles que vise le test de mutation (voir CONTRIBUTING).

## Trois niveaux

Chaque niveau s'emploie sans adopter celui du dessus.

1. **Accès aux documents**, le cœur : recherche SRU, ARK, notices, pagination, texte, ALTO, IIIF, presse, tables des matières, provenance facultative (`fetch_*`), erreurs typées, espacement selon les quotas publiés. C'est là que vont les efforts.
2. **Constitution de corpus** : `Corpus.fetch` télécharge en masse, reprend sans réseau, garde les réponses d'origine et la requête qui a choisi les documents ; `Corpus.status` dit ce qui manque.
3. **Archivage et outillage** : exports BagIt et RO-Crate, revalidation (`max_age`, `revalidate`), limiteur partagé dans Redis, schémas JSON de la CLI, prototype de serveur MCP (`scripts/mcp_server.py`). Ces parties sont **gelées** : maintenues telles quelles, sans ajout tant qu'un cas d'usage identifié ne le demande pas (voir la doctrine dans [`AGENTS.md`](https://github.com/maribakulj/gallica-sdk/blob/main/AGENTS.md)).

L'API Python est l'interface de référence. La CLI et le serveur MCP n'exposent que ce qui leur sert : une opération n'a pas besoin d'une commande.

## Non-objectifs

Serveur web, interface graphique, cache distribué, framework de plugins, compatibilité avec les anciens wrappers Gallica, parallélisme qui contournerait l'espacement des requêtes.

## Validation

- tests hors ligne, dont des tests qui rejouent de vraies réponses de la passerelle (`tests/fixtures/gateway`) ;
- typage strict (mypy) et lint (ruff) ;
- tous les tests hors ligne sur Python 3.11 à 3.14 sous Linux, et sur la version la plus récente sous macOS et Windows ;
- une panne plantée pour chaque garantie critique de [garanties.md](garanties.md) ;
- construction du wheel et du sdist, installation dans des environnements neufs ;
- tests en direct contre la passerelle (`pytest -m live`), dans un workflow séparé.
