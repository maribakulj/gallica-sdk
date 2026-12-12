# Corpus

`Corpus` télécharge un ensemble de documents Gallica dans un répertoire local et sait reprendre un téléchargement interrompu. Il passe par les méthodes ordinaires du SDK : l'espacement des requêtes et les nouvelles tentatives du client `Gallica` s'appliquent sans changement.

## Création

```python
from gallica import Gallica

with Gallica() as g:
    corpus = g.corpus([
        "bpt6k5738219s",
        "ark:/12148/bpt6k5460422k",
    ])
```

Les ARK sont normalisés et dédupliqués ; l'ordre de première apparition est conservé.

Un corpus peut aussi partir d'une recherche, et garde alors la trace de la façon dont la liste a été obtenue :

```python
with Gallica() as g:
    walk = g.search_all('dc.title all "Etretat"', collapsing=False)
    corpus = g.corpus(walk)          # lit toute la recherche
    corpus.selection["search"]       # requête, dates, totaux, statut du parcours
    corpus.selection["without_ark"]  # notices de partenaires, laissées de côté
```

`g.corpus(results)` prend de même une page de `g.search()`. Cette sélection est inscrite dans `runs.jsonl` à chaque exécution et relue par `Corpus.status(…).selection`.

## Métadonnées

```python
report = corpus.fetch("./corpus")  # metadata=True par défaut
```

`documents/<ark>/metadata.json` contient les champs Dublin Core et les autres données de la notice (`datestamp`, `document_type`, `ocr_quality`…). La réponse d'origine est à côté, dans `oai_record.xml`.

**Droits.** La notice ne donne qu'un texte libre (`dc:rights`, « domaine public »). La déclaration de droits normalisée et la mention à afficher sont dans le manifeste IIIF : demandez-le avec `iiif_manifest=True` (`documents/<ark>/iiif_manifest.json`) pour tout corpus destiné à être redistribué. Ce service n'accepte que 5 requêtes par minute : compter environ 13 s par document.

## Texte, ALTO et images

Ces artefacts sont page par page. Ils exigent `views` : une liste de numéros de vue (à partir de 1) ou `"all"`.

```python
report = corpus.fetch(
    "./corpus",
    text=True,
    alto=True,
    images=True,
    views=[1, 2, 3],
    image_width=1000,
)
```

```text
documents/<ark>/oai_record.xml              la notice, telle que reçue
documents/<ark>/metadata.json               ce que le SDK y lit
documents/<ark>/pagination.xml              telle que reçue
documents/<ark>/pages/1/text.txt            texte simple UTF-8
documents/<ark>/pages/1/text.received.txt   la réponse du service
documents/<ark>/pages/1/alto.xml            déclaration d'encodage corrigée
documents/<ark>/pages/1/alto.received.xml   la réponse du service, si elle diffère
documents/<ark>/pages/1/image-1000.jpg      telle que reçue
...
```

### La réponse d'origine

Quand le SDK change ce qu'il a reçu (sauts de ligne du texte brut, déclaration d'encodage fausse de l'ALTO, lecture de la notice), il garde la réponse à côté du résultat, octet pour octet, avec sa propre empreinte. Quand il ne change rien, le fichier est la réponse elle-même. Le journal dit pour chaque artefact où est la réponse (`received_path`, `received_sha256`), ce qui a été fait (`transformation`), quelle adresse a répondu (`source_url`), quand (`retrieved_at`) et ce que la réponse nomme (`identity`, `identity_scopes`, voir [`identite.md`](identite.md)). On peut donc prouver ce que Gallica servait, ou refaire la transformation avec une autre version du SDK.

### Absent, vide ou en échec

- **Document sans OCR** : il faut que tout ce qui a été demandé soit d'accord. La pagination dit `hasContent=false`, la notice ne donne pas de qualité d'OCR (`nqamoyen` nul), et trois vues réparties dans le document (la première, celle du milieu, la dernière) n'ont ni ALTO (erreur 500) ni texte. Le texte et l'ALTO sont alors notés absents (`item.absences`, `CorpusAbsence`, avec la preuve, sa date et les vues essayées), et le document est complet. La pagination seule ne suffit pas : en décembre 2026, elle annonce `false` pour `bpt6k426164t`, dont la notice donne `nqamoyen` 22,63 et dont l'ALTO et le texte sont servis. Au premier désaccord, les vues demandées sont téléchargées comme d'habitude. Cette vérification coûte au plus six requêtes par document ; la reprise ne la refait pas, sauf avec `resume=False`, `max_age` dépassé ou une notice changée.
- **Accès refusé** (401 ou 403) : c'est un échec (`GallicaAccessError`, non `retryable`), jamais une absence d'OCR, car un refus ne dit rien de ce qui existe. Les enregistrements sonores sont dans ce cas : leur ALTO est refusé, et un corpus qui le demande n'est pas complet.
- **Vue sans texte** dans un document océrisé (page blanche, planche) : `text.txt` est un fichier vide, d'issue `empty`.
- **Échec** : la réponse n'a pas pu être obtenue ou a été refusée (`item.failure_details`). Le type d'erreur distingue un document inexistant (`GallicaNotFoundError`), retiré (`GallicaGoneError`), à accès restreint (`GallicaAccessError`) ou une panne (`GallicaServerError`). Une erreur 500 sur l'ALTO d'un document dont rien ne prouve qu'il est sans OCR est une panne : `retryable`. Les images répondent parfois 502 (30 vues sur 112 au premier passage du banc, le 10 décembre 2026) ; la plupart étaient servies quelques minutes plus tard, huit ne l'étaient toujours pas une demi-heure après. Ces échecs sont `retryable` : relancez la même commande, seuls les fichiers manquants sont redemandés.

- Le texte est récupéré vue par vue (service texte brut par vue).
- Avant les pages d'un document, sa pagination est téléchargée et conservée (`documents/<ark>/pagination.xml`, une requête par document). Une vue demandée qui n'y figure pas est enregistrée comme échec `ViewNotFound`, sans requête : le service renverrait sinon un texte vide, comme pour une vue sans texte. Si la pagination elle-même échoue, aucune page de ce document n'est demandée : seul l'échec de la pagination figure dans le rapport (avec son `retryable`), et une reprise refait la pagination puis les pages.
- Les images sont rangées par largeur (`image-<largeur>.jpg`) : demander une autre largeur ajoute un fichier sans écraser le précédent.
- Coût d'une première exécution, par document : 1 requête pour la notice (`metadata=True`), 1 pour la pagination (dès que texte, ALTO ou images sont demandés), puis 1 par vue existante et par type d'artefact. Par exemple, l'ALTO et l'image de 2 vues : 1 + 1 + 2 × 2 = 6 requêtes. Une reprise qui trouve tout sur le disque n'en fait aucune (`report.skipped`).
- Avec `views="all"`, toutes les vues de la pagination sont traitées. Attention au volume : un livre de 400 pages représente 400 requêtes par type d'artefact. À la reprise, la pagination déjà enregistrée est réutilisée ; supprimez `pagination.xml` pour la relire (si un document a gagné des vues, une vue nouvelle serait sinon notée `ViewNotFound`).
- `text`, `alto` ou `images` sans `views` lève `ValueError`.

## Reprise

Avec `resume=True` (par défaut), un fichier déjà présent est réutilisé sans requête seulement si :

- son enregistrement dans le journal porte le même type, le même ARK et les mêmes paramètres ;
- sa taille et son SHA-256 n'ont pas changé, ni ceux de la réponse d'origine ;
- les validateurs de la version courante du SDK l'acceptent encore, comme à la réception : notice OAI de cet ARK (en-tête et identifiants Dublin Core), pagination qui ne nomme pas un autre document, manifeste IIIF complet dont aucun canvas ne nomme un autre document, texte en UTF-8, ALTO de ce document et de cette vue, JPEG complet. Un fichier qu'ils refusent (par exemple après la correction d'un validateur) est téléchargé à nouveau, et le journal le dit (`"event": "rejected"`, avec la raison).

Un fichier absent, modifié ou tronqué est téléchargé à nouveau. `resume=False` télécharge tout.

**Mode strict et reprise.** Le mode strict (`Gallica(strict=True)`, voir [identite.md](identite.md)) s'applique aux réponses reçues pendant l'exécution. Un fichier réutilisé est relu par les mêmes validateurs, qui refusent toujours une réponse sur un autre document ; mais une réponse invérifiable, acceptée par une exécution non stricte, reste réutilisée. Le plan de chaque exécution enregistre `strict` (voir [Exécutions et plan](#exécutions-et-plan)). Pour qu'un corpus entier passe le mode strict, téléchargez-le en mode strict dans un nouveau répertoire, ou avec `resume=False`.

### Fraîcheur

Une copie peut être intègre et dépassée : Gallica peut ré-océriser un document ou corriger sa notice. Deux réglages, inscrits dans le plan :

- `max_age=timedelta(days=30)` refuse les fichiers récupérés il y a plus longtemps ;
- `revalidate="if-changed"` relit la notice de chaque document (une requête par document) et compare son `datestamp` OAI à celui de la notice stockée : s'il a changé, tout le document est téléchargé à nouveau ; sinon, les autres fichiers sont réutilisés.

### Ce que prouvent les dates

Chaque artefact stocké garde le `datestamp` de la notice lue par son exécution (`version`, `None` si l'exécution n'a pas lu la notice). Chaque document reçoit un statut `temporal` dans le rapport, le manifest et `Corpus.status` :

- `one-run` : tous ses artefacts viennent d'une seule exécution ;
- `same-notice` : ils viennent de plusieurs exécutions qui ont lu le même `datestamp` (toujours le cas, au moins, avec `revalidate="if-changed"`) ;
- `notice-changed` : ils viennent d'exécutions qui ont lu des `datestamp` différents : la notice a changé entre-temps, et le corpus mêle deux états ;
- `unknown` : ils viennent de plusieurs exécutions dont l'une n'a pas lu la notice.

Le `datestamp` dit quand la notice a changé ; la BnF ne publie pas d'indice plus fin (la pagination ne porte ni `ETag` ni `Last-Modified`, voir quotas.md). Aucun de ces statuts ne prouve donc que l'OCR ou les images n'ont pas changé : une ré-océrisation sans changement de notice n'est pas détectée.

Chaque fichier est écrit dans un fichier temporaire du même dossier, synchronisé sur le disque (`fsync`), puis renommé : un fichier final n'est jamais partiel. Il est inscrit au journal avant que la requête suivante parte. Une interruption (coupure, `Ctrl-C`, erreur locale) ne fait donc perdre que l'artefact en cours ; l'exécution suivante reprend là où la précédente s'est arrêtée.

Un seul processus peut écrire dans un répertoire à la fois : un second `fetch` sur le même répertoire lève `CorpusLockedError`.

### Grands corpus

`Corpus.fetch_iter(...)` prend les mêmes arguments que `fetch` et rend le résultat de chaque document dès qu'il est traité, sans les garder : la mémoire ne croît pas avec le nombre d'artefacts. Restent en mémoire la liste des ARK demandés (une chaîne par document) et, pour un corpus tiré d'une recherche, les notices laissées de côté. Le répertoire reste verrouillé jusqu'à la fin de l'itération ; fermez l'itérateur (`iterator.close()`) pour le libérer plus tôt.

```python
for item in gallica.corpus(arks).fetch_iter("corpus", text=True, views="all"):
    if item.failure_details:
        print(item.ark, item.error)
```

Pour la reprise, le journal est indexé dans `.artifacts-index.sqlite`. Cet index est un cache : le journal reste la seule référence. L'index retient la part du journal qu'il a lue, rattrape les lignes nouvelles, et repart de zéro si le journal a été remplacé ou si l'index est endommagé. On peut le supprimer sans autre coût qu'une relecture du journal ; il n'est pas exporté.

Mesure (`scripts/bench_corpus_scale.py`, workflow `scale` sur un runner GitHub) : un million d'artefacts (20 000 documents, métadonnées, pagination et 48 vues de texte), reprise sans réseau, chaque fichier relu, vérifié par SHA-256 et revalidé : 45 Mo de mémoire et de 3 à 15 minutes selon le disque, dont l'attente fait l'essentiel de la durée. L'état du corpus (`status_iter`) et les exports lisent eux aussi le journal en flux : leur mémoire est la même à 20 000 et à 80 000 artefacts (moins de 50 Mo). Le sac est une copie complète du corpus : prévoyez la place, et du temps (chaque fichier est écrit jusqu'au disque).

### Interruptions

La reprise est éprouvée par un test de propriétés (`tests/test_corpus_interruptions.py`, 500 tirages à chaque exécution de la CI) : une ou deux pannes sont simulées à n'importe quel appel d'écriture du corpus, avant, pendant ou après son effet. Une panne « pendant » laisse ce que laisserait un processus tué : un fichier temporaire abandonné, ou une ligne de journal coupée à n'importe quel octet. Après reprise, le répertoire contient exactement les fichiers d'une exécution sans panne, chaque enregistrement du journal correspond au fichier sur disque, une exécution suivante ne refait aucune requête, et l'export (qui revérifie tout) réussit. Les fichiers temporaires abandonnés (`.<nom>.….tmp`) ne sont jamais pris pour des artefacts ; on peut les supprimer.

## Journal

`artifacts.jsonl` est le journal sur lequel repose la reprise. Chaque ligne décrit un artefact stocké (`"event": "stored"`), ce que le document n'a pas (`"event": "absent"`) ou un échec (`"event": "failed"`) :

```json
{
  "event": "stored",
  "ark": "bpt6k5738219s",
  "artifact": {
    "kind": "image",
    "path": "documents/bpt6k5738219s/pages/1/image-1000.jpg",
    "parameters": {"view": 1, "width": 1000, "format": "jpg"},
    "fingerprint": "…",
    "sha256": "…",
    "size": 123456,
    "source_url": "https://openapi.bnf.fr/image/iiif/gallica/1.0.0/image/v3/ark:/12148/bpt6k5738219s/f1/full/1000,/0/default.jpg",
    "media_type": "image/jpeg",
    "retrieved_at": "2026-12-05T10:00:00Z",
    "ark": "bpt6k5738219s",
    "sdk_version": "1.0.0",
    "run_id": "0193a6f0-5c1e-7d2a-9b41-6c3e8f0a2d17",
    "version": "2018-04-26",
    "outcome": "stored",
    "received_path": "documents/bpt6k5738219s/pages/1/image-1000.jpg",
    "received_sha256": "…",
    "received_size": 123456,
    "transformation": null,
    "identity": "unverifiable",
    "identity_scopes": [],
    "encoding": null,
    "encoding_declared": null,
    "ocr_date": null,
    "ocr_software": null,
    "headers": {"content-type": "image/jpeg"}
  }
}
```

Le `fingerprint` identifie la demande ; le `sha256` identifie le contenu écrit ; `source_url` est l'adresse qui a répondu. Pour un ALTO, `ocr_date` et `ocr_software` reprennent la date et le logiciel d'océrisation écrits dans le fichier : un corpus peut mêler des pages océrisées à des années d'écart, dont les textes et les scores de confiance ne se comparent pas sans précaution.

## Exécutions et plan

Chaque appel de `fetch` (ou de `fetch_iter`) est une **exécution** : elle reçoit un `run_id` (UUID version 7, donc classé par date) que portent toutes les lignes qu'elle écrit, dans le journal comme dans le manifest. Elle exécute un **plan** : la passerelle, les documents, les artefacts, les vues, la largeur des images et le mode strict demandés. `plan_id` est le SHA-256 du plan en JSON canonique : deux exécutions de même `plan_id` ont demandé la même chose, par exemple une reprise.

`runs.jsonl` reçoit une ligne au début de chaque exécution (`"event": "started"`, avec le plan entier, la sélection, l'espacement des requêtes appliqué et la version du SDK) et une ligne à sa fin (`"event": "finished"`, avec le nombre de documents traités). Une exécution sans ligne de fin a été interrompue.

```python
run = corpus.fetch_iter("corpus", text=True, views="all")
run.run_id, run.plan_id, run.plan   # connus avant le premier document
for item in run:
    ...
```

## État du corpus, sans réseau

`Corpus.status(répertoire)` compare ce que demande le plan de la dernière exécution à ce que contient le répertoire, document par document, sans aucune requête :

```python
status = Corpus.status("corpus", verify=True)
status.complete                  # tout ce qui existe est stocké
status.count("absent")           # ce que les documents n'ont pas
status.count("failed")           # derniers essais en échec
for document in status.documents:
    for artifact in document.artifacts:
        artifact.path, artifact.state, artifact.error_type, artifact.retryable
```

Chaque artefact attendu est dans l'un de six états : `stored` (fichier et réponse d'origine présents, de la taille enregistrée ; avec `verify=True`, de la même empreinte SHA-256), `empty` (de même, mais sans contenu), `absent` (le document n'a pas d'OCR), `failed` (le dernier essai a échoué ; `error_type` et `retryable` disent pourquoi), `damaged` (enregistré, mais le fichier manque ou a changé) ou `missing` (jamais tenté, par exemple après une interruption). Les artefacts de page sont attendus pour les vues que contient la pagination stockée ; une vue demandée qui n'existe pas apparaît en `failed` (`ViewNotFound`). En ligne de commande : `gallica corpus-status corpus --verify` donne les comptes et les premiers documents incomplets (`--all` : tout).

Ce rapport contient un objet par artefact. Pour un très grand corpus, `status_iter` donne les documents un par un, sans les garder :

```python
walk = Corpus.status_iter("corpus")
for document in walk:
    if not document.complete:
        print(document.ark)
walk.complete, walk.counts       # pour tout le corpus, une fois le parcours fini
```

## Manifest

`manifest.jsonl` reçoit une ligne de synthèse par document traité (statut, chemins relatifs au répertoire du corpus, artefacts, échecs). Dans le rapport Python, les chemins (`metadata_path`, `text_paths`...) sont ceux du répertoire passé à `fetch`.

## Erreurs

Une erreur du service (`GallicaError`) est enregistrée pour l'artefact concerné ; les autres artefacts du même document et les documents suivants sont quand même traités. Chaque échec indique `error_type`, `message`, `status_code` (si HTTP) et `retryable` (vrai pour les erreurs passagères : connexion, 429, 502, 503, 504).

Les autres exceptions (erreur de programmation, disque plein, interruption) ne sont pas absorbées : elles arrêtent l'exécution, et la reprise repart du journal.

## Rapport

```python
report.items       # un CorpusItemResult par document
report.successes   # au moins un artefact téléchargé, aucun échec
report.skipped     # tout a été réutilisé
report.failures    # au moins un échec
report.retryable   # échecs qui peuvent réussir en relançant
report.journal_path
report.manifest_path
report.run_id      # l'exécution, et le plan qu'elle a suivi
report.plan_id
```

`CorpusItemResult` : `ark`, `status`, `metadata_path`, `iiif_manifest_path`, `text_paths`, `alto_paths`, `image_paths`, `artifacts` (des `CorpusArtifactRecord`), `absences` (des `CorpusAbsence`), `failure_details` (des `CorpusArtifactFailure`), `error`.

## Exports : BagIt et RO-Crate, CSV

```python
from gallica.export import export_bag

export_bag(
    "corpus-etretat",
    "corpus-etretat-bag",
    title="Plage d'Étretat",
    description="Texte et ALTO de la vue 10, pour une étude de cas.",
    license_url="http://rightsstatements.org/vocab/NoC-NC/1.0/",
    author="Nom de la personne",      # facultatif
    publisher="Nom de l'organisation",  # facultatif
)
```

ou `gallica export corpus-etretat corpus-etretat-bag --title … --description … --license …`.

Le résultat est un sac [BagIt 1.0](https://www.rfc-editor.org/rfc/rfc8493) (manifestes SHA-256 et SHA-512, `bag-info.txt` avec `Payload-Oxum`) dont le dossier `data/` est un [RO-Crate 1.1](https://w3id.org/ro/crate/1.1). Il contient les fichiers du corpus, les réponses d'origine, `runs.jsonl` (ce qui a été demandé, quand, à partir de quelle recherche), `artifacts.jsonl` (le dernier état de chaque artefact), `artifacts.csv` (la même chose en table) et `ro-crate-metadata.json`.

**Ce qui n'est pas dans le sac.** Un corpus incomplet s'exporte aussi, et le sac le dit : les échecs et les absences sont dans le journal et dans la table, et une phrase de synthèse figure dans `bag-info.txt` (`Internal-Sender-Description`) et dans le crate (`#completeness`). Le rapport donne `complete`, `failed` et `missing`. Le dossier `data/` reste un répertoire de corpus : `Corpus.status("corpus-etretat-bag/data")` répond la même chose que sur l'original.

**Provenance.** Le crate décrit chaque fichier (type de média, taille, date de récupération), la réponse dont il est tiré (`isBasedOn`), l'adresse qui a répondu (`contentUrl`), le document Gallica (permalien, ARK, titre, droits) et chaque exécution (`CreateAction` : dates, issue, version du SDK, fichiers obtenus).

**Droits et source, par document.** Les droits des documents Gallica varient : domaine public, documents sous droits, documents de partenaires. Deux informations sont reprises, sans être confondues :

| Origine | Dans la table | Dans le crate |
|---|---|---|
| manifeste IIIF : déclaration de droits (URI) et mention à afficher | `rights_uri`, `required_statement` | `license`, `creditText` du document |
| notice : `dc:rights` et `dc:source`, en texte libre | `dc_rights`, `dc_source` | `dcRights`, `dcSource` (termes Dublin Core) |

Les deux peuvent différer : une notice dit « domaine public » quand le manifeste du même document déclare [NoC-NC](http://rightsstatements.org/vocab/NoC-NC/1.0/) (pas de droit d'auteur, usage non commercial seulement). Le manifeste n'est dans le corpus que si `iiif_manifest=True` a été demandé ; `without_rights_statement` compte les documents pour lesquels il manque.

Titres, droits et sources sont écrits dans la table tels que la notice les donne. Pour ouvrir la table dans un tableur, `spreadsheet_safe=True` (ou `--spreadsheet-safe`) met une apostrophe devant ceux qui commencent par `=`, `+`, `-` ou `@`, qu'un tableur exécuterait comme une formule ; les valeurs exactes restent dans `metadata.json`.

**Table CSV seule.** `export_csv(corpus, "corpus.csv")` (ou `gallica export-csv corpus corpus.csv`) écrit la table sans copier les fichiers : une ligne par artefact stocké ou en échec, et une par type d'artefact qu'un document n'a pas. La colonne `outcome` dit lequel : `stored`, `empty`, `failed` ou `absent` ; `error` dit pourquoi. Chaque fichier est d'abord comparé au journal, comme pour le sac.

Garanties :

- chaque fichier est relu et comparé au journal (taille et SHA-256) avant d'être copié ; un fichier absent ou modifié arrête l'export (`ExportError`) ;
- le sac est construit à côté de la destination (`.<nom>.partial`) puis renommé : un export interrompu ne laisse rien à la destination, qui ne doit pas exister. Si l'export a été tué, supprimez ce répertoire avant de recommencer : le SDK ne l'efface pas, car un autre export pourrait être en train de l'écrire ;
- un fichier que les contrôles d'une version plus récente ont refusé n'est pas exporté, sauf s'il a été téléchargé à nouveau ; le `artifacts.jsonl` du sac ne garde que le dernier état de chaque artefact, l'historique complet reste dans le corpus ;
- le répertoire du corpus est verrouillé pendant l'export, comme pendant `fetch`, sauf s'il est en lecture seule ;
- la licence est obligatoire (RO-Crate 1.1 l'exige) et n'est jamais devinée. Indiquez celle qui s'applique au corpus, en tenant compte des droits de chaque document.

Les deux formats sont vérifiés en CI par des validateurs tiers, `bagit` (Bibliothèque du Congrès) et `rocrate-validator` (profil `ro-crate-1.1`, exigences obligatoires) : `pip install 'gallica-sdk[validation]'` installe les mêmes pour vérifier un export.

## Hors du périmètre

Pas de parallélisme ni d'asynchrone (l'espacement des requêtes le rendrait inutile), pas de PDF, pas d'export DataFrame.
