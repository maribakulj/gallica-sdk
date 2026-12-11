# gallica-sdk

`gallica-sdk` est un client Python typé pour [Gallica](https://gallica.bnf.fr), la bibliothèque numérique de la BnF. Toutes les requêtes passent par la passerelle officielle d'API de la BnF (`https://openapi.bnf.fr`), sans clé ni compte.

Il sert aux notebooks, scripts et chaînes de traitement : recherche, métadonnées, texte OCR, ALTO, images IIIF, périodiques et téléchargement de corpus avec reprise.

```bash
pip install "git+https://github.com/maribakulj/gallica-sdk"
```

La bibliothèque n'est pas encore publiée sur PyPI : `pip install gallica-sdk` ne marchera qu'à partir de sa première version publiée. D'ici là, remplacez `gallica-sdk[…]` par `gallica-sdk[…] @ git+https://github.com/maribakulj/gallica-sdk` dans les commandes de cette documentation.

Python 3.11 ou plus récent. Seule dépendance : `httpx`.

**Statut : bêta.** L'API peut encore changer avant la 1.0. Ce qui reste à faire, et pourquoi, est décrit dans la [feuille de route](https://github.com/maribakulj/gallica-sdk/blob/main/docs/feuille-de-route-v1.md).

## En bref

```python
from gallica import Gallica

with Gallica() as gallica:
    results = gallica.search('dc.title all "Etretat"', maximum_records=3)
    for record in results:
        print(record.ark, record.title, record.first("date"))

    document = gallica.document("ark:/12148/bpt6k5738219s")
    print(document.metadata().record.title)

    page = document.page(10)
    text = page.text()               # texte OCR de la vue 10
    alto = page.alto()               # OCR localisé : alto.text(), lignes, mots, confiance
    image = page.image(width=1000)   # JPEG via IIIF
```

Un ARK s'écrit sous la forme nue (`bpt6k5738219s`), `ark:/12148/bpt6k5738219s` ou une URL Gallica. `Page` désigne une **vue** (une image du document, `f10` dans un lien Gallica), numérotée à partir de 1 : ce n'est pas le numéro imprimé sur la page, que donne `pagination()`. `gallica.document()` ne fait aucune requête : les requêtes partent quand on demande des données.

## Ce que fait le SDK

- **Recherche** : une page SRU (`search`), toutes les pages (`search_all`), catégories d'affinage (`categories`). Guide : [`docs/search.md`](https://github.com/maribakulj/gallica-sdk/blob/main/docs/search.md).
- **Documents** : notice Dublin Core, pagination, table des matières, texte du document, recherche dans l'OCR avec positions des mots, manifeste IIIF. Guide : [`docs/documents.md`](https://github.com/maribakulj/gallica-sdk/blob/main/docs/documents.md).
- **Pages** : texte, ALTO, `info.json` et image IIIF, images précalculées (vignette à haute résolution).
- **Périodiques** : années, numéros d'une année, numéros d'un jour. Guide : [`docs/periodicals.md`](https://github.com/maribakulj/gallica-sdk/blob/main/docs/periodicals.md).
- **Corpus** : téléchargement dans un répertoire, écritures atomiques, journal, reprise vérifiée par SHA-256, erreurs isolées par fichier. Guide : [`docs/corpus.md`](https://github.com/maribakulj/gallica-sdk/blob/main/docs/corpus.md).

```python
with Gallica() as gallica:
    report = gallica.corpus(["bpt6k5738219s"]).fetch(
        "./corpus",
        text=True,
        alto=True,
        views=[1, 2, 3],
    )
print(len(report.successes), "téléchargés,", len(report.skipped), "déjà présents,", len(report.failures), "en échec")
```

## Une passerelle partagée : le SDK ralentit pour vous

Le SDK espace lui-même ses requêtes d'après les [quotas publiés par la BnF](https://api.bnf.fr/fr/conditions-dutilisation-et-quotas-des-api-gallica), dont il n'utilise que 90 % : un plafond global, un intervalle par opération et un budget d'octets par minute pour les images IIIF. Les pauses sont partagées par tous les clients d'un même processus, y compris entre fils d'exécution, et par toutes les commandes `gallica` d'un même utilisateur. Les erreurs passagères (connexion, 429, 502, 503, 504) sont réessayées un nombre limité de fois, en respectant `Retry-After`.

Cet espacement est partagé par tous les clients d'**un** programme. Deux scripts lancés en même temps ne se voient pas : ensemble, ils dépasseraient les quotas. Pour en lancer plusieurs, donnez-leur un [limiteur partagé](https://github.com/maribakulj/gallica-sdk/blob/main/docs/quotas.md#un-limiteur-partagé).

Conséquence : un corpus de quelques centaines de pages prend des minutes, pas des secondes. C'est voulu. Détails : [`docs/quotas.md`](https://github.com/maribakulj/gallica-sdk/blob/main/docs/quotas.md).

## Erreurs

Les erreurs du service héritent de `GallicaError`, et aucune exception `httpx` ne sort de l'API publique ; un argument invalide lève `ValueError` ou `TypeError` avant toute requête. Une réponse tronquée, en HTML ou qui nomme un autre document lève une erreur au lieu de passer pour un résultat. Certaines réponses ne disent pas de quel document elles parlent (le texte brut, les octets d'une image) : le champ `identity` et le mode strict le signalent (voir [`docs/identite.md`](https://github.com/maribakulj/gallica-sdk/blob/main/docs/identite.md)). Seule exception, imposée par le service : le texte d'une vue sans texte, ou d'une vue qui n'existe pas, arrive vide (`""`) ; vérifiez le numéro avec `page_count()`, le nombre de vues qui ont une image, si besoin. Chaque erreur indique si une nouvelle tentative peut réussir (`retryable`).

```python
from gallica import GallicaError, GallicaNotFoundError

try:
    alto = page.alto()
except GallicaNotFoundError:
    ...
except GallicaError as error:
    print(type(error).__name__, error, error.retryable)
```

Guide : [`docs/errors.md`](https://github.com/maribakulj/gallica-sdk/blob/main/docs/errors.md).

## Ligne de commande

```bash
gallica search 'dc.title all "Etretat"' --limit 3
gallica metadata bpt6k5738219s
gallica text bpt6k5738219s 10
gallica corpus corpus-etretat bpt6k5738219s --text --views 1-20
gallica capabilities
```

Une enveloppe JSON par appel (`ok`, `data`, `identity`, `provenance`, `warnings`, ou `error`), codes de sortie documentés. Guide : [`docs/cli.md`](https://github.com/maribakulj/gallica-sdk/blob/main/docs/cli.md).

## Pour les programmes et les agents

`capabilities()` (ou `gallica capabilities`) décrit chaque opération publique : appel, paramètres et types lus dans le code, services de la passerelle utilisés et contraintes. Voir [`docs/agents.md`](https://github.com/maribakulj/gallica-sdk/blob/main/docs/agents.md), [`docs/capabilities.md`](https://github.com/maribakulj/gallica-sdk/blob/main/docs/capabilities.md) et [`AGENTS.md`](https://github.com/maribakulj/gallica-sdk/blob/main/AGENTS.md).

## API publique

L'API publique est ce qu'exporte `gallica` (`gallica.__all__`). Elle suit le versionnement sémantique à partir de 1.0 : voir [`docs/public-api.md`](https://github.com/maribakulj/gallica-sdk/blob/main/docs/public-api.md). Pour passer d'une version 0.x à 1.0 : [`docs/migration.md`](https://github.com/maribakulj/gallica-sdk/blob/main/docs/migration.md).

<!-- BEGIN GENERATED: canonical-capabilities -->
```text
Gallica.document(ark) -> Document
Gallica.periodical(ark) -> Periodical
Gallica.corpus(arks) -> Corpus
Gallica.search(query, *, start_record=1, maximum_records=50, collapsing=True) -> SearchResults
Gallica.search_all(query, *, limit=None, page_size=50, collapsing=True, start_record=1) -> SearchWalk
Gallica.categories(query) -> Categories
Document.page(number) -> Page
Document.metadata() -> DocumentMetadata
Document.pagination() -> Pagination
Document.fetch_metadata() -> Fetched[DocumentMetadata]
Document.fetch_pagination() -> Fetched[Pagination]
Document.fetch_iiif_manifest() -> Fetched[IIIFPresentationManifest]
Document.page_count() -> int
Document.toc() -> TocDocument
Document.text() -> str
Document.search_text(query, *, page=None, start_result=None) -> ContentSearchResults
Document.search_text_all(query, *, page=None, limit=None) -> Iterator[ContentSearchItem]
Document.iiif_manifest() -> IIIFPresentationManifest
Page.text() -> str
Page.alto() -> AltoPage
Page.fetch_text() -> Fetched[str]
Page.fetch_alto() -> Fetched[AltoPage]
Page.fetch_image(*, region=None, width=None, height=None, fmt='jpg') -> Fetched[bytes]
Page.iiif_alto() -> AltoPage
Page.evidence(query) -> tuple[Evidence, ...]
Page.iiif_info() -> IIIFImageInfo
Page.image(*, region=None, width=None, height=None, fmt='jpg') -> bytes
Page.tiles() -> tuple[Region, ...]
Page.precomputed_image(size='thumbnail') -> bytes
SearchResults.write_jsonl(path) -> Path
Periodical.years() -> tuple[int, ...]
Periodical.issues(year) -> tuple[Issue, ...]
Periodical.all_issues() -> IssueList
Periodical.issues_on(when) -> tuple[Issue, ...]
Periodical.issue(when) -> Issue | None
Corpus.fetch(output, *, metadata=True, text=False, alto=False, images=False, iiif_manifest=False, views=None, image_width=1000, resume=True, max_age=None, revalidate='never', max_pause=1:00:00) -> CorpusReport
Corpus.fetch_iter(output, *, metadata=True, text=False, alto=False, images=False, iiif_manifest=False, views=None, image_width=1000, resume=True, max_age=None, revalidate='never', max_pause=1:00:00) -> CorpusRun
Corpus.status(output, *, verify=False) -> CorpusStatusReport
Corpus.status_iter(output, *, verify=False) -> CorpusStatusWalk
```
<!-- END GENERATED: canonical-capabilities -->

## Exemples et notebooks

Les scripts d'[`examples/`](https://github.com/maribakulj/gallica-sdk/tree/main/examples) sont exécutés hors ligne à chaque intégration, sur des réponses réelles de la passerelle enregistrées dans `tests/fixtures/gateway`.

Trois notebooks sont exécutés chaque semaine contre la passerelle (workflow `live`) :

- [`notebooks/01_search_and_metadata.ipynb`](https://github.com/maribakulj/gallica-sdk/blob/main/notebooks/01_search_and_metadata.ipynb) : recherche et métadonnées ;
- [`notebooks/02_resumable_corpus.ipynb`](https://github.com/maribakulj/gallica-sdk/blob/main/notebooks/02_resumable_corpus.ipynb) : corpus et reprise ;
- [`notebooks/03_document_structure_and_iiif.ipynb`](https://github.com/maribakulj/gallica-sdk/blob/main/notebooks/03_document_structure_and_iiif.ipynb) : pagination, table des matières et IIIF.

## Documentation

- [`docs/getting-started.md`](https://github.com/maribakulj/gallica-sdk/blob/main/docs/getting-started.md) : premiers pas ;
- [`docs/search.md`](https://github.com/maribakulj/gallica-sdk/blob/main/docs/search.md) : recherche SRU et catégories ;
- [`docs/documents.md`](https://github.com/maribakulj/gallica-sdk/blob/main/docs/documents.md) : documents, pages, texte, ALTO, IIIF ;
- [`docs/periodicals.md`](https://github.com/maribakulj/gallica-sdk/blob/main/docs/periodicals.md) : périodiques ;
- [`docs/corpus.md`](https://github.com/maribakulj/gallica-sdk/blob/main/docs/corpus.md) : corpus et reprise ;
- [`docs/quotas.md`](https://github.com/maribakulj/gallica-sdk/blob/main/docs/quotas.md) : espacement des requêtes et nouvelles tentatives ;
- [`docs/errors.md`](https://github.com/maribakulj/gallica-sdk/blob/main/docs/errors.md) : erreurs ;
- [`docs/identite.md`](https://github.com/maribakulj/gallica-sdk/blob/main/docs/identite.md) : identité des réponses, mode strict ;
- [`docs/cli.md`](https://github.com/maribakulj/gallica-sdk/blob/main/docs/cli.md) : ligne de commande ;
- [`docs/journalisation.md`](https://github.com/maribakulj/gallica-sdk/blob/main/docs/journalisation.md) : User-Agent et journal ;
- [`docs/garanties.md`](https://github.com/maribakulj/gallica-sdk/blob/main/docs/garanties.md) : chaque garantie et le test qui la prouve ;
- [`docs/agents.md`](https://github.com/maribakulj/gallica-sdk/blob/main/docs/agents.md) et [`docs/capabilities.md`](https://github.com/maribakulj/gallica-sdk/blob/main/docs/capabilities.md) : description des opérations ;
- [`docs/public-api.md`](https://github.com/maribakulj/gallica-sdk/blob/main/docs/public-api.md) : API publique et compatibilité ;
- [`docs/migration.md`](https://github.com/maribakulj/gallica-sdk/blob/main/docs/migration.md) : passer à 1.0 ;
- [`docs/architecture.md`](https://github.com/maribakulj/gallica-sdk/blob/main/docs/architecture.md) et [`docs/adr/`](https://github.com/maribakulj/gallica-sdk/blob/main/docs/adr/README.md) : organisation du code et décisions ;
- [`docs/releasing.md`](https://github.com/maribakulj/gallica-sdk/blob/main/docs/releasing.md) et [`docs/repository-governance.md`](https://github.com/maribakulj/gallica-sdk/blob/main/docs/repository-governance.md) : publication et règles du dépôt.

## Développement

```bash
python -m venv .venv
source .venv/bin/activate        # PowerShell : .venv\Scripts\Activate.ps1
python -m pip install -e '.[dev]'

ruff check src tests scripts examples
mypy src/gallica
python scripts/generate_docs.py --check
pytest -m 'not live'             # hors ligne
pytest -m live tests/live        # contre la passerelle : environ 25 requêtes espacées
```

La CI lance les tests sur Python 3.11 à 3.14 sous Linux et une partie d'entre eux sous macOS et Windows ; elle vérifie aussi le typage strict, une couverture minimale et le paquet construit. Voir [`CONTRIBUTING.md`](https://github.com/maribakulj/gallica-sdk/blob/main/CONTRIBUTING.md) et [`SECURITY.md`](https://github.com/maribakulj/gallica-sdk/blob/main/SECURITY.md).

## Hors du périmètre

PDF (la passerelle ne publie pas de service PDF), téléchargement implicite de toutes les vues, API asynchrone, parallélisme qui contournerait l'espacement des requêtes, export DataFrame.

## Licence

Le code est sous licence Apache 2.0. Les documents et images de Gallica ont leurs propres conditions d'utilisation, publiées sur gallica.bnf.fr.
