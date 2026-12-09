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
gallica --pretty --raw metadata bpt6k5738219s
```

`gallica --version` affiche la version installée. Les commandes réseau passent par le même client que l'API Python, avec le même espacement des requêtes. Chaque commande correspond à une opération de `gallica capabilities` (`gallica.cli.COMMANDS` ; un test vérifie la correspondance).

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

Les erreurs de syntaxe détectées par l'analyseur d'arguments (option inconnue, `--limit 51`) sont écrites en texte sur la sortie d'erreur, avec le code 2, sans objet JSON.
