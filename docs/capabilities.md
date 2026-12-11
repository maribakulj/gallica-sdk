# Matrice de capacités

Cette page liste toutes les opérations publiques du SDK. La table est générée depuis `capabilities()` : les signatures et les types de retour sont lus dans le code, seuls la description, les services de la passerelle et les contraintes sont écrits à la main.

```bash
python scripts/generate_docs.py          # régénère la table
python scripts/generate_docs.py --check  # échoue si elle n'est plus à jour (CI)
```

La même description est disponible en JSON : `gallica capabilities` ou `Gallica.capabilities()`.

## Opérations

<!-- BEGIN GENERATED: canonical-capabilities -->
| Appel | Description | Services de la passerelle | Contraintes |
|---|---|---|---|
| `Gallica.document(ark) -> Document` | Create a handle for one document (no request). | aucun | accepts a bare ARK name, ark:/12148/... or a Gallica or gateway URL |
| `Gallica.periodical(ark) -> Periodical` | Create a handle for a periodical title (no request). | aucun | use the title's ARK (cb...), not an issue ARK |
| `Gallica.corpus(arks) -> Corpus` | Create a resumable corpus from ARKs (no request). | aucun | ARKs are normalized and deduplicated, first-seen order kept<br>also takes the result of search or search_all: the query and its report are recorded |
| `Gallica.search(query, *, start_record=1, maximum_records=50, collapsing=True) -> SearchResults` | Run one SRU (CQL) query and return one page of records. | `/recherche/sru/gallica/1.0.0/sru` | maximum_records between 1 and 50<br>an invalid query raises GallicaQueryError or a 500<br>each record carries its absolute position and its ARK (uri)<br>collapsing=False lists every record; total_uncollapsed gives that total |
| `Gallica.search_all(query, *, limit=None, page_size=50, collapsing=True, start_record=1) -> SearchWalk` | Iterate over every record of an SRU query. | `/recherche/sru/gallica/1.0.0/sru` | page_size between 1 and 50<br>pages are requested lazily<br>raises GallicaIncompleteResultsError if the service stops early<br>a record seen twice, or a total that changes, raises GallicaIncompleteResultsError<br>an exhaustive walk asks the total again at the end (one more request)<br>walk.report gives status, totals, times and anomalies once the walk ends |
| `Gallica.categories(query) -> Categories` | Return refinement categories for an SRU query. | `/recherche/sru/gallica/1.0.0/categories` | counts are approximate<br>the service returns at most 20 values per category |
| `Document.page(number) -> Page` | Create a handle for one view of a document (no request). | aucun | view numbers start at 1 |
| `Document.metadata() -> DocumentMetadata` | Return the Dublin Core record of a document. | `/document/oaidc/gallica/1.0.0/OAIRecord` | the raw XML is kept in raw_xml |
| `Document.pagination() -> Pagination` | Return the list of views and page labels. | `/document/pagination/gallica/1.0.0/Pagination` | view numbers start at 1 |
| `Document.fetch_metadata() -> Fetched[DocumentMetadata]` | Document.metadata with the response it comes from. | `/document/oaidc/gallica/1.0.0/OAIRecord` | returns a Fetched: value, content as received, url, retrieved_at, identity |
| `Document.fetch_pagination() -> Fetched[Pagination]` | Document.pagination with the response it comes from. | `/document/pagination/gallica/1.0.0/Pagination` | returns a Fetched: value, content as received, url, retrieved_at, identity |
| `Document.fetch_iiif_manifest() -> Fetched[IIIFPresentationManifest]` | Document.iiif_manifest with the response it comes from. | `/presentation/iiif/gallica/1.0.0/presentation/v3/ark:/12148/{ark}/manifest.json` | returns a Fetched: value, content as received, url, retrieved_at, identity |
| `Document.page_count() -> int` | Return the number of image views. | `/document/pagination/gallica/1.0.0/Pagination` |  |
| `Document.toc() -> TocDocument` | Return the table of contents (TEI or legacy HTML). | `/document/tdm/gallica/1.0.0/Toc` | the upstream representation is kept |
| `Document.text() -> str` | Return the plain OCR text of the whole document. | `/texte/brut/gallica/1.0.0/ark:/12148/{ark}.texteBrut` | deprecated by the BnF (DeprecationWarning): use Page.text per view<br>pages are separated by \f, but views without text are skipped, so pieces do not match view numbers |
| `Document.search_text(query, *, page=None, start_result=None) -> ContentSearchResults` | Search the OCR of one document (one page of hits). | `/occurence/texte/gallica/1.0.0/ContentSearch`<br>`/position/texte/gallica/1.0.0/ContentSearch` | item.view is the view number of item.page_id ('PAG_64' -> 64)<br>page= takes a view number; only then do hits carry word rectangles and alto_id<br>the raw payload is kept in raw_xml |
| `Document.search_text_all(query, *, page=None, limit=None) -> Iterator[ContentSearchItem]` | Iterate over every OCR hit in one document. | `/occurence/texte/gallica/1.0.0/ContentSearch`<br>`/position/texte/gallica/1.0.0/ContentSearch` | raises GallicaIncompleteResultsError if the service stops early |
| `Document.iiif_manifest() -> IIIFPresentationManifest` | Return the IIIF Presentation 3 manifest. | `/presentation/iiif/gallica/1.0.0/presentation/v3/ark:/12148/{ark}/manifest.json` | the raw JSON is kept in raw_json |
| `Page.text() -> str` | Return the plain OCR text of one view. | `/texte/brut/gallica/1.0.0/ark:/12148/{ark}/f{view}.texteBrut` | a view without text returns an empty string<br>the service also answers a view that does not exist with an empty text; check page_count() |
| `Page.alto() -> AltoPage` | Return the OCR of one view: text, lines, words with their place, and the ALTO XML. | `/texte/ocr/gallica/1.0.0/RequestDigitalElement`<br>`/document/pagination/gallica/1.0.0/Pagination`<br>`/texte/brut/gallica/1.0.0/ark:/12148/{ark}/f{view}.texteBrut` | a mislabelled ISO-8859-1 declaration is corrected<br>a document without OCR raises GallicaNoOcrError: after an HTTP 500 only, two more requests (pagination and text) check it<br>a view that does not exist raises GallicaNotFoundError |
| `Page.fetch_text() -> Fetched[str]` | Page.text with the response it comes from. | `/texte/brut/gallica/1.0.0/ark:/12148/{ark}/f{view}.texteBrut` | returns a Fetched, with the encoding used and whether the response declared it |
| `Page.fetch_alto() -> Fetched[AltoPage]` | Page.alto with the response it comes from. | `/texte/ocr/gallica/1.0.0/RequestDigitalElement`<br>`/document/pagination/gallica/1.0.0/Pagination`<br>`/texte/brut/gallica/1.0.0/ark:/12148/{ark}/f{view}.texteBrut` | returns a Fetched; identity is partial: ALTO gives the ARK's number, not the ARK |
| `Page.fetch_image(*, region=None, width=None, height=None, fmt='jpg') -> Fetched[bytes]` | Page.image with the response it comes from. | `/image/iiif/gallica/1.0.0/image/v3/ark:/12148/{ark}/f{view}/{region}/{size}/0/default.{fmt}`<br>`/image/iiif/gallica/1.0.0/image/v3/ark:/12148/{ark}/f{view}/info.json` | returns a Fetched; url gives the region and the size obtained |
| `Page.iiif_alto() -> AltoPage` | Return the ALTO published with the IIIF manifest. | `/presentation/iiif/gallica/1.0.0/presentation/v3/ark:/12148/{ark}/f{view}/alto.xml` |  |
| `Page.evidence(query) -> tuple[Evidence, ...]` | Locate every occurrence of a query on one view, with its IIIF region and permalink. | `/position/texte/gallica/1.0.0/ContentSearch`<br>`/image/iiif/gallica/1.0.0/image/v3/ark:/12148/{ark}/f{view}/info.json` | two requests: ContentSearch positions, then info.json<br>boxes are scaled from the page space to the image; different aspect ratios raise<br>each Evidence carries the identity status of the responses |
| `Page.iiif_info() -> IIIFImageInfo` | Return the IIIF Image info.json of one view. | `/image/iiif/gallica/1.0.0/image/v3/ark:/12148/{ark}/f{view}/info.json` |  |
| `Page.image(*, region=None, width=None, height=None, fmt='jpg') -> bytes` | Return one view, or a region of it, as an image through IIIF. | `/image/iiif/gallica/1.0.0/image/v3/ark:/12148/{ark}/f{view}/{region}/{size}/0/default.{fmt}`<br>`/image/iiif/gallica/1.0.0/image/v3/ark:/12148/{ark}/f{view}/info.json` | a whole view defaults to 1000 px wide, a region to full resolution up to 1500 px per side<br>a region costs one info.json request per view<br>IIIF transfers share a byte budget per minute |
| `Page.tiles() -> tuple[Region, ...]` | Return the regions that cover one view at full resolution. | `/image/iiif/gallica/1.0.0/image/v3/ark:/12148/{ark}/f{view}/info.json` | pass each region to Page.image |
| `Page.precomputed_image(size='thumbnail') -> bytes` | Return a precomputed image of one view. | `/image/gallica/1.0.0/ark:/12148/{ark}/f{view}.{size}` | size is thumbnail, lowres, medres or highres |
| `SearchResults.write_jsonl(path) -> Path` | Write the records of one result page to a JSON Lines file (no request). | aucun | one line per record; parent directories are created; the file is overwritten |
| `Periodical.years() -> tuple[int, ...]` | Return the years for which issues are listed. | `/date/periodique/gallica/1.0.0/Issues` |  |
| `Periodical.issues(year) -> tuple[Issue, ...]` | Return every issue listed for one year. | `/date/periodique/gallica/1.0.0/Issues` | date is None when the service only knows the year or month, or contradicts itself (problem says why)<br>listings are kept ten minutes per client |
| `Periodical.all_issues() -> IssueList` | Return every issue, and whether the count is the one announced. | `/date/periodique/gallica/1.0.0/Issues` | one request per year |
| `Periodical.issues_on(when) -> tuple[Issue, ...]` | Return every issue published on one day. | `/date/periodique/gallica/1.0.0/Issues` |  |
| `Periodical.issue(when) -> Issue \| None` | Return the issue published on one day, or None. | `/date/periodique/gallica/1.0.0/Issues` | raises GallicaAmbiguousIssueError when several issues share the day; use issues_on |
| `Corpus.fetch(output, *, metadata=True, text=False, alto=False, images=False, iiif_manifest=False, views=None, image_width=1000, resume=True, max_age=None, revalidate='never', max_pause=1:00:00) -> CorpusReport` | Download documents' artifacts into a directory, resumably. | `/document/oaidc/gallica/1.0.0/OAIRecord`<br>`/document/pagination/gallica/1.0.0/Pagination`<br>`/texte/brut/gallica/1.0.0/ark:/12148/{ark}/f{view}.texteBrut`<br>`/texte/ocr/gallica/1.0.0/RequestDigitalElement`<br>`/image/iiif/gallica/1.0.0/image/v3/ark:/12148/{ark}/f{view}/full/{width},/0/default.jpg`<br>`/presentation/iiif/gallica/1.0.0/presentation/v3/ark:/12148/{ark}/manifest.json` | text, ALTO and images need views: view numbers or 'all'<br>page-level artifacts first read the pagination; views beyond it fail as ViewNotFound<br>a document without OCR has its text and ALTO recorded as absent once the pagination, the notice and up to three views agree<br>the response as received is stored beside what is derived from it<br>if the pagination fails, no page of that document is requested; resume retries<br>files are fsynced and journaled one by one; resume checks size and SHA-256<br>service errors are recorded per artifact; other exceptions propagate<br>one writer per directory |
| `Corpus.fetch_iter(output, *, metadata=True, text=False, alto=False, images=False, iiif_manifest=False, views=None, image_width=1000, resume=True, max_age=None, revalidate='never', max_pause=1:00:00) -> CorpusRun` | Like Corpus.fetch, yielding each document's result without keeping them. | `/document/oaidc/gallica/1.0.0/OAIRecord`<br>`/document/pagination/gallica/1.0.0/Pagination`<br>`/texte/brut/gallica/1.0.0/ark:/12148/{ark}/f{view}.texteBrut`<br>`/texte/ocr/gallica/1.0.0/RequestDigitalElement`<br>`/image/iiif/gallica/1.0.0/image/v3/ark:/12148/{ark}/f{view}/full/{width},/0/default.jpg`<br>`/presentation/iiif/gallica/1.0.0/presentation/v3/ark:/12148/{ark}/manifest.json` | same artifacts, journal and resume as Corpus.fetch<br>memory does not grow with the corpus: the journal is indexed in SQLite<br>the directory stays locked until the iteration ends or the iterator is closed<br>returns a CorpusRun that knows its run_id and plan_id before the first document |
| `Corpus.status(output, *, verify=False) -> CorpusStatusReport` | Expected against stored artifacts of a corpus directory, document by document. | aucun | no request: reads runs.jsonl, artifacts.jsonl and the stored files<br>expects what the plan of the last run asked for<br>verify=True also checks the SHA-256 of every stored file |
| `Corpus.status_iter(output, *, verify=False) -> CorpusStatusWalk` | Like Corpus.status, yielding each document's status without keeping them. | aucun | memory does not grow with the corpus<br>returns a CorpusStatusWalk: plan and runs at once, counts and complete as it goes |
<!-- END GENERATED: canonical-capabilities -->

Les chemins de service sont relatifs à `https://openapi.bnf.fr` (ou au `base_url` donné à `Gallica`). `{ark}`, `{view}`, `{width}`, `{fmt}` et `{size}` sont remplacés à l'appel.

## Modèles renvoyés

- SRU : `SearchResults` (total et `DublinCoreRecord`) ;
- Categories : `Categories` (valeurs, comptes approximatifs, JSON d'origine) ;
- OAIRecord : `DocumentMetadata` (Dublin Core répétable, champs techniques, XML d'origine) ;
- Pagination : `Pagination` (nombre de vues, libellés de pages, XML d'origine) ;
- Toc : `TocDocument` (TEI ou ancien HTML, contenu d'origine conservé) ;
- IIIF Presentation : `IIIFPresentationManifest` ; IIIF Image : `IIIFImageInfo` ;
- ContentSearch : `ContentSearchResults` (extraits ; avec `page=`, dimensions de la page et rectangles des mots).

Chaque modèle conserve la réponse d'origine (`raw_xml` ou `raw_json`).

## Non pris en charge

Le PDF n'est pas exposé : la passerelle ne publie pas de service PDF.
