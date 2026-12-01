# Corpus

`Corpus` compose les primitives documentaires existantes du SDK. Il ne crée aucun nouveau transport réseau et reste synchrone afin que les quotas, retries et règles de throttling du client `Gallica` restent la source unique de vérité.

## Création

```python
from gallica import Gallica

with Gallica() as g:
    corpus = g.corpus([
        "bpt6k5738219s",
        "ark:/12148/bpt6k5460422k",
    ])
```

Les ARK sont normalisés, dédupliqués et conservent l'ordre de leur première apparition.

## Métadonnées et texte

```python
report = corpus.fetch(
    "./corpus",
    metadata=True,
    text=True,
    resume=True,
)
```

Pour chaque ARK :

```text
documents/<ark>/metadata.json
documents/<ark>/text.txt
```

`metadata.json` contient les champs Dublin Core structurés, `indexing_mode`, `ocr_quality` lorsqu'ils existent, et `raw_xml`, la chaîne XML source décodée par le client. Le JSON est une projection, pas une copie octet pour octet de la réponse HTTP. L'identité de contrat des métadonnées passe à 2 : les projections anciennes sans XML sont récupérées à nouveau à la prochaine demande explicite de métadonnées.

## ALTO et images

Les artefacts page par page exigent une liste explicite de vues :

```python
report = corpus.fetch(
    "./corpus",
    metadata=False,
    alto=True,
    images=True,
    views=[1, 2, 3],
    image_width=1000,
    resume=True,
)
```

Disposition :

```text
documents/<ark>/pages/1/alto.xml
documents/<ark>/pages/1/image-1000.jpg
documents/<ark>/pages/2/alto.xml
documents/<ark>/pages/2/image-1000.jpg
```

Les vues doivent être des entiers `>= 1`. Elles sont dédupliquées en conservant l'ordre. `alto=True` ou `images=True` sans `views` déclenche une `ValueError` : le SDK n'interprète jamais implicitement « toutes les pages ».

La largeur d'image par défaut est 1000 px. Au-delà de 1000 px, les appels passent par le bucket IIIF HD du transport.

## Reprise vérifiée

`resume=True` ne considère plus qu'un fichier existant est automatiquement valide. Chaque artefact demandé est associé à un fingerprint de requête et à une preuve d'intégrité enregistrée dans le manifest.

Pour être réutilisé, un artefact doit satisfaire simultanément :

- le même type de ressource et les mêmes paramètres de requête ;
- le même fingerprint de contrat ;
- la même taille en octets ;
- le même SHA-256 que lors de son écriture validée.

Les images de largeurs différentes coexistent (`image-800.jpg`, `image-1000.jpg`, etc.). Un fichier modifié ou tronqué est récupéré à nouveau. Lors d'une reprise d'un corpus antérieur, un ancien `image.jpg` peut être copié vers le nouveau chemin si son fingerprint, ses paramètres, sa taille et son SHA-256 correspondent à la demande. Le fichier historique reste intact et la version du SDK ayant produit les octets est conservée.

Un ancien `manifest.jsonl` ne contenant pas ces informations de provenance est traité comme non fiable pour la reprise : les artefacts sont régénérés avant d'être enregistrés dans le nouveau format.

Les fichiers texte et binaires sont écrits dans un fichier temporaire unique du même répertoire, synchronisés avec `fsync`, puis remplacés atomiquement avec `os.replace`. Un événement de succès est ensuite ajouté et synchronisé dans `artifact-events.jsonl` avant de commencer l'artefact suivant. En cas d'interruption entre l'écriture du fichier et celle du journal, un fichier sans preuve concordante est récupéré à nouveau. Cette garantie concerne la reprise après interruption de processus sur un système de fichiers local, pas une transaction distribuée ni une garantie contre toute coupure électrique.

## Manifest

Chaque document traité conserve sa ligne de synthèse dans :

```text
manifest.jsonl
```

Le nouveau journal `artifact-events.jsonl` enregistre immédiatement chaque succès ou échec d'artefact. La reprise consulte les deux fichiers, avec priorité au journal. Les lignes JSON non exploitables sont ignorées et une fin de ligne tronquée est isolée lors de la prochaine écriture. Les lignes de synthèse conservent leurs champs historiques, dont `artifacts`, contenant pour chaque ressource validée :

```json
{
  "kind": "image",
  "path": "documents/bpt6k5738219s/pages/1/image-1000.jpg",
  "fingerprint": "...sha256...",
  "sha256": "...sha256 du contenu...",
  "size": 123456,
  "parameters": {
    "view": 1,
    "width": 1000,
    "format": "jpg"
  },
  "sdk_version": "0.2.0rc1",
  "ark": "bpt6k5738219s",
  "source_service": "iiif-image",
  "source_request_url": "https://gallica.bnf.fr/iiif/ark:/12148/bpt6k5738219s/f1/full/1000,/0/native.jpg",
  "recorded_at": "2026-12-01T10:00:00Z",
  "stored_media_type": "image/jpeg",
  "transformation": "identity-bytes",
  "contract_version": 1
}
```

`source_request_url` décrit l'URL de requête nominale issue des constructeurs communs au client HTTP ; ce n'est pas une observation de l'URL finale après redirection. `recorded_at` est l'instant UTC d'enregistrement de la preuve locale, pas une date de modification amont. `stored_media_type` décrit la représentation stockée, pas l'en-tête MIME HTTP : pour le texte OCR, HTML reconnaissable est identifié, sinon le type reste inconnu (`null`). Le nom historique `text.txt` demeure pour compatibilité ; son contenu n'est pas nécessairement du texte brut. `transformation` distingue les octets ALTO/images inchangés, la projection JSON avec XML décodé et le texte HTTP décodé/réencodé en UTF-8. Les champs absents des enregistrements historiques restent `null`, notamment lors d'une migration d'image. Une reprise ne modifie pas la date d'acquisition locale ni la provenance d'origine. Le SDK ne déduit pas de droits de réutilisation ni de fraîcheur amont à partir de ces champs.

Le fingerprint représente la demande logique, pas le contenu. Le SHA-256 représente le contenu réellement écrit. Cette séparation permet de détecter à la fois un changement de paramètres et une corruption du fichier.

Une exécution entièrement `skipped` n'ajoute pas de nouvel événement ni de ligne de synthèse. Le schéma de journalisation est versionné 4 ; les enregistrements historiques munis d'une preuve d'intégrité restent lisibles. Un verrou système sur `.corpus.lock` empêche deux écrivains de traiter simultanément le même répertoire. Le fichier de verrou persiste, mais le verrou est libéré à la fermeture du descripteur, y compris à la fin du processus. Ne pas supprimer ce fichier pendant une acquisition.

## Erreurs

Une exception ordinaire sur un ARK produit un `CorpusItemResult(status="error")` et le traitement continue avec l'ARK suivant. Seuls les artefacts dont la provenance a été établie pendant l'exécution ou validée à partir du manifest sont signalés comme valides dans le résultat.

`KeyboardInterrupt`, `SystemExit` et les autres exceptions héritant directement de `BaseException` ne sont pas absorbées. Une erreur de stockage (`OSError`), de journalisation ou de verrouillage interrompt l'acquisition plutôt que de produire un rapport de succès trompeur.

## Rapport

```python
report.successes
report.failures
report.skipped
report.items
report.manifest_path
```

Chaque élément est un `CorpusItemResult` avec :

```text
ark
status
metadata_path
text_path
alto_paths
image_paths
artifacts
error
```

`artifacts` contient des `CorpusArtifactRecord` avec fingerprint, checksum, taille, paramètres et version du SDK ayant produit l'artefact.

## Limites actuelles

La ligne 0.2 ne propose volontairement pas encore :

- sélection implicite de toutes les vues ;
- parallélisme ;
- async ;
- Parquet/DataFrame ;
- PDF ;
- téléchargement de manifests IIIF Presentation.

Ces fonctionnalités ne doivent être ajoutées que si elles conservent les garanties de reprise, de quotas et d'audit du manifest.
