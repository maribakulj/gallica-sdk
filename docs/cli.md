# CLI

La commande `gallica` est installée avec le paquet. Chaque appel écrit **un** objet JSON sur la sortie standard. Les options globales se placent avant la commande : `--pretty` indente, `--raw` ajoute les réponses telles que reçues, `--strict` refuse les réponses qui ne disent pas de quelle ressource elles parlent.

```bash
gallica capabilities                      # description des opérations, sans requête
gallica search 'gallica all "Verdun"' --limit 5 --start-record 1
gallica categories 'gallica all "Verdun"'
gallica metadata bpt6k5738219s
gallica page-count bpt6k5738219s
gallica pagination bpt6k5738219s
gallica toc bpt6k5738219s
gallica iiif-manifest btv1b8427279v
gallica iiif-info bpt6k5738219s 10
gallica text bpt6k5738219s 10
gallica evidence bpt6k5738219s 10 Etretat
gallica years cb344551004
gallica issues cb344551004 1840
gallica export corpus-etretat corpus-etretat-bag --title … --description … --license …
gallica export-csv corpus-etretat corpus-etretat.csv
gallica corpus-status corpus-etretat --verify
gallica --pretty --raw metadata bpt6k5738219s
```

`gallica --version` affiche la version installée. Les commandes réseau passent par le même client que l'API Python. `search --ungrouped` compte et liste les documents un par un, sans regrouper les volumes ni les numéros (voir [search.md](search.md)). Chaque commande correspond à une opération de `gallica capabilities` (`gallica.cli.COMMANDS`). Une opération sans commande a sa raison dans `gallica.cli.NOT_IN_CLI` (une poignée sans requête, des octets, un parcours sans borne) ; un test vérifie la parité dans les deux sens.

## Espacement entre les commandes

Chaque commande est un processus, mais toutes celles d'un même utilisateur partagent leur espacement et les pauses demandées par la passerelle : une boucle `for` dans un terminal, ou un agent qui enchaîne les appels, respecte les quotas comme un seul programme. Une commande peut donc attendre avant d'envoyer sa requête (6,7 s entre deux `search`).

L'état est un fichier SQLite, `$XDG_STATE_HOME/gallica-sdk/limiter.sqlite` (`~/.local/state/…` par défaut, `%LOCALAPPDATA%` sous Windows). La variable d'environnement `GALLICA_LIMITER` donne un autre fichier, par exemple commun à plusieurs utilisateurs ou à vos propres scripts (voir [quotas.md](quotas.md)), ou `off` pour ne rien partager. Si le fichier ne peut pas être ouvert, la commande s'exécute quand même et le dit dans `warnings`.

## Schémas

Tout ce que la CLI écrit sur la sortie standard est décrit par un JSON Schema 2020-12, [`docs/reference/cli-output.schema.json`](reference/cli-output.schema.json) : l'enveloppe de réussite et d'échec, et pour chaque commande la forme de `data`. Le schéma est généré depuis les dataclasses elles-mêmes (`gallica.schema`, sans pydantic) par `scripts/generate_docs.py`, et les tests valident avec `jsonschema` la sortie réelle de chaque commande, avec et sans `--raw`, ainsi que des erreurs : il ne peut pas dériver du code. Les objets sont fermés (`additionalProperties: false`) : un champ ajouté au SDK change le schéma dans la même PR.

[`agent/mcp-tools.json`](../agent/mcp-tools.json) donne, pour un serveur MCP qui exécuterait ces commandes, un descripteur par commande (nom, description, schéma d'entrée lu dans l'analyseur d'arguments, avec les bornes, et l'opération correspondante). `scripts/mcp_server.py` est un prototype de serveur MCP (stdio, JSON-RPC 2.0, sans dépendance) qui s'appuie sur ces descripteurs : `tools/list` les sert, `tools/call` exécute la commande dans le processus, comme la CLI (même client, même espacement des requêtes), et renvoie son enveloppe en texte et en `structuredContent`. Un échec du service ou un argument refusé est un résultat d'outil `isError`, pas une erreur de protocole. `export` et `export-csv` écrivent où on le leur demande : ne branchez ce serveur qu'à un client de confiance. Le prototype ne fait pas partie de l'API publique.

```json
{"mcpServers": {"gallica": {"command": "python", "args": ["scripts/mcp_server.py"]}}}
```

## Réussite

```json
{
  "ok": true,
  "command": "metadata",
  "data": {"ark": "bpt6k5738219s", "record": {"ark": "…", "fields": {"title": ["…"]}}, "…": "…"},
  "identity": {"status": "verified", "signals": ["header/identifier=…"]},
  "provenance": {"sdk_version": "1.0.0", "gateway": "https://openapi.bnf.fr", "retrieved_at": "2026-12-09T18:00:00+00:00"},
  "warnings": []
}
```

- `data` : le résultat typé, champ pour champ (les noms sont ceux de l'API Python). Les réponses brutes (`raw_xml`, `raw_json`, `raw`) n'y figurent qu'avec `--raw` ; les octets exacts (`Pagination.raw_content`) n'ont pas de forme JSON fidèle et restent accessibles par l'API Python ou un corpus.
- `identity` : le contrôle d'identité du résultat (`verified`, `unverifiable`, `contradicted`, voir [identite.md](identite.md)), `null` quand l'opération n'en a pas. Les preuves de `evidence` portent chacune le leur.
- `provenance` : version du SDK, passerelle interrogée, heure (UTC) de l'appel.
- `warnings` : avertissements émis pendant l'appel, par exemple un service déclaré obsolète par la BnF.

## Échec

```json
{"ok": false, "error": {"type": "GallicaRateLimitError", "message": "…", "retryable": true, "status": 429, "reference": null, "not_before": "2026-12-09T18:01:00+00:00"}}
```

Le message est aussi écrit sur la sortie d'erreur (`gallica: GallicaNotFoundError: …`). `not_before` est renseigné quand le service a indiqué un délai (`Retry-After`). `reference` est la référence d'incident donnée par la passerelle, à citer en cas de signalement.

## Codes de sortie

| Code | Sens |
|---|---|
| 0 | réussite |
| 1 | erreur du service ou réponse invalide, non transitoire |
| 2 | argument invalide (option inconnue, ARK mal formé, borne dépassée) |
| 3 | erreur transitoire (`retryable`) : connexion, 429, 502, 503, 504 ; réessayer après `not_before` |
| 4 | identité : la réponse porte sur une autre ressource, ou, avec `--strict`, ne dit pas laquelle |

Les erreurs de syntaxe détectées par l'analyseur d'arguments (option inconnue, `--limit 51`) ont la même enveloppe, avec le type `UsageError` ; l'aide de la commande est écrite sur la sortie d'erreur. Une erreur du système (disque plein, droits insuffisants) ou imprévue aussi, avec le code 1.
