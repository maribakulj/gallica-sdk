# Erreurs et limitations

## Erreurs HTTP et réseau

Les méthodes réseau reposent sur `httpx`. Après les retries bornés du transport, une réponse HTTP non récupérable ou une erreur réseau persistante remonte sous forme d'exception plutôt que d'être transformée silencieusement en valeur vide.

Cette règle est importante : une absence de donnée et une panne réseau ne sont pas la même chose.

SRU et ContentSearch exigent un compteur explicite, entier et non négatif ; un compteur absent, dupliqué (SRU), ou incompatible avec les éléments retournés constitue une erreur de protocole. Les diagnostics SRU lèvent `GallicaResponseError` même si le serveur renvoie HTTP 200. Une recherche réellement vide avec un compteur explicite égal à zéro reste valide. OAIRecord sans élément Dublin Core est rejeté plutôt que converti en métadonnées vides. Un compteur positif ne garantit pas à lui seul l'exhaustivité d'une page ou d'une recherche paginée.

## Réponses HTTP 200 invalides

Gallica peut répondre `HTTP 200` avec un contenu qui ne correspond pas à la ressource demandée. `gallica-sdk` vérifie plusieurs contrats de contenu avant d'accepter la réponse.

Les erreurs détectées par cette validation remontent sous forme de :

```python
from gallica import GallicaResponseError
```

Exemples :

- page HTML renvoyée à la place d'un ALTO ;
- XML ALTO avec une racine inattendue ou dépourvu de structure `Layout/Page` (une page blanche reste admissible) ;
- page HTML renvoyée à la place d'une image IIIF, signature binaire non reconnue ou incohérence entre signature, type MIME image et format demandé ;
- objet JSON étranger à IIIF Presentation, manifeste dont le type déclaré est incorrect ou canvas sans identifiant/type valide ;
- SRU/OAIRecord/ContentSearch avec une structure XML incompatible ;
- `info.json` IIIF sans dimensions valides ;
- requête `.texteBrut` redirigée vers un challenge anti-bot Gallica.

### Limites de validation des représentations

Pour les images, la validation reconnaît les signatures JPEG, PNG, GIF, TIFF, WebP, JP2 et BMP. `Page.image()` rejette avant requête les formats pour lesquels aucune signature n'est implémentée. Ce contrôle n'est pas un décodage intégral : une image tronquée ou corrompue après son en-tête peut encore être acceptée. La validation ALTO et IIIF Presentation est également structurelle et minimale, et ne constitue pas une certification complète de conformité aux standards. Une version IIIF Presentation inconnue sans structure reconnaissable n'est pas acceptée comme manifeste.

### Particularité de `.texteBrut`

Le nom du qualifier est trompeur : le service public `.texteBrut` peut légitimement servir un document HTML contenant l'en-tête bibliographique et le texte OCR. Le SDK n'interprète donc pas `text/html` comme une erreur pour cette primitive.

Il distingue en revanche cette représentation légitime d'un challenge anti-bot identifié par l'URL finale ou des marqueurs spécifiques au challenge. Cette règle est volontairement spécifique à `.texteBrut` : pour ALTO ou une image IIIF, une page HTML reste une réponse invalide.

`GallicaResponseError` hérite de `GallicaError`. Cette première taxonomie reste volontairement petite ; elle distingue déjà une réponse externe sémantiquement invalide d'une simple absence de donnée.

## Entrées invalides

Le SDK valide les contraintes qu'il connaît avant de lancer certaines requêtes :

- ARK normalisable ;
- vues strictement positives ;
- tailles de page SRU dans la limite supportée ;
- vues explicites requises pour les téléchargements ALTO/images de `Corpus`.

## Corpus

`Corpus.fetch()` isole les erreurs au niveau de chaque artefact demandé. L'échec d'une métadonnée n'empêche donc pas, à lui seul, la récupération du texte, d'un ALTO ou d'une image pour le même ARK. Les artefacts réussis sont conservés dans le manifest et peuvent être réutilisés lors d'un `resume` ultérieur.

La compatibilité avec le rapport historique est conservée : `report.failures` renvoie toujours les items en erreur et `item.error` reste une chaîne de synthèse. Pour un traitement fiable, utilisez les détails structurés :

```python
report = corpus.fetch("./corpus", metadata=True, text=True, resume=True)

for item in report.failures:
    print(item.ark, item.retryable)
    for failure in item.failure_details:
        print(
            failure.kind,
            failure.path,
            failure.fingerprint,
            failure.parameters,
            failure.error_type,
            failure.message,
            failure.retryable,
        )
```

Chaque échec conserve donc le même fingerprint de requête que celui qui aurait identifié un artefact réussi, ainsi que ses paramètres et la version du SDK. Le manifest JSONL ajoute également `_manifest_version`, `_sdk_version` et `_written_at`. Un échec d'image à 800 px n'est plus historiquement indiscernable d'un échec à 3000 px, prouesse jusque-là réservée aux journaux qui détestent leurs lecteurs.

`report.retryable` renvoie les items en erreur qui contiennent au moins une panne classée comme transitoire. Cette classification est volontairement conservatrice : erreurs de transport `httpx` et statuts HTTP `429`, `500`, `502`, `503`, `504` sont retryables ; une erreur sémantique ou locale n'est pas automatiquement rejouable.

Les interruptions système ne sont pas absorbées. Le journal `artifact-events.jsonl` conserve les preuves par artefact avant la fin du document. Les erreurs de stockage, de journalisation et de verrouillage interrompent l'acquisition ; elles ne sont pas assimilées à un échec ordinaire du service. Le manifest, le journal, les écritures atomiques et les checksums permettent ensuite de reprendre le traitement sans approuver automatiquement un fichier présent sur disque.

## Valeur absente

Certaines opérations ont une absence de résultat normale. Par exemple :

```python
issue = periodical.issue(date_value)
```

peut retourner `None` lorsqu'aucun numéro n'est résolu.

## XML non modélisé

Les modèles structurés issus de SRU, OAIRecord et ContentSearch conservent `raw_xml`. Lorsqu'une information Gallica n'est pas encore représentée dans un champ typé, il faut utiliser la réponse source plutôt que supposer que l'information n'existe pas.

## Fonctionnalités volontairement non supportées

Une capacité absente n'est pas automatiquement un bug. PDF reste non supporté parce que les formes automatisées historiques testées n'ont pas produit un contrat reproductible. De même, le SDK ne propose pas de sélection implicite de toutes les pages.

La référence programmable est la meilleure source pour distinguer :

- capacité supportée ;
- service connu mais non supporté ;
- preuve live récente ou devenue stale.

## Limites locales du transport

Un corps HTTP de succès dépassant `max_response_bytes` lève `GallicaError` plutôt que de retourner une représentation tronquée. Les réponses HTTP d'erreur gardent leur statut et leurs en-têtes même lorsque leur corps est trop volumineux ; dans ce cas l'extension httpx `gallica_body_discarded` vaut `True`. Les limites locales ne sont pas des réponses d'absence documentaire. Voir [quotas](quotas.md).

## Parcours paginés

`search_all()` et `search_text_all()` vérifient les compteurs annoncés, les tailles des pages et les offsets. Une page vide avant la fin annoncée, un compteur qui change pendant le parcours ou une page de résultats strictement identique déjà rencontrée déclenche `GallicaResponseError`. Les résultats déjà rendus avant une erreur ne sont pas annulés : ils doivent être considérés comme un parcours partiel, pas comme un corpus exhaustif. Un `limit` explicite permet toujours de s'arrêter volontairement sans requête supplémentaire. Les pages courtes non vides sont suivies à partir du nombre réellement reçu.

SRU 1.2 peut fournir `recordPosition` et `nextRecordPosition` (voir [spécification SRU 1.2](https://loc.gov/standards/sru/sru-1-2.html)). Lorsqu'ils sont présents, ils doivent correspondre à la position demandée et aux notices retournées ; le marqueur de continuation est omis à la fin. Les marqueurs absents restent admissibles. La détection d'une page identique est conservatrice : deux pages véritablement distinctes mais indiscernables dans les champs modélisés sont traitées comme ambiguës, et non dédupliquées silencieusement. Même avec un compteur stable, aucune garantie de snapshot, d'unicité individuelle ou de complétude absolue n'est possible sur un index distant mutable.
