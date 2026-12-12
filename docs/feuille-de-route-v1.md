# Feuille de route vers la 1.0

Date : 9 décembre 2026. Base : commit `bbd2c55` (`1.0.0rc1`, publiée seulement sur TestPyPI).

Ce document décrit la refonte qui mène `gallica-sdk` à une version 1.0 utilisable en production et dans un cadre de recherche. Il s'appuie uniquement sur des sources publiques :

- la documentation des API Gallica sur [api.bnf.fr](https://api.bnf.fr/fr/catalogue-des-api-de-gallica), dont la page [Conditions d'utilisation et quotas des API Gallica](https://api.bnf.fr/fr/conditions-dutilisation-et-quotas-des-api-gallica), qui fait référence ;
- les réponses réelles de la passerelle `https://openapi.bnf.fr`, enregistrées dans `tests/fixtures/gateway` ;
- un audit critique du code au commit `bbd2c55`, dont chaque point a été reproduit.

Marques utilisées :

- **[doc]** : écrit dans la documentation publique d'api.bnf.fr ;
- **[observé]** : constaté sur le code ou sur une réponse réelle de la passerelle ;
- **[à mesurer]** : à établir par une mesure sur l'API publique avant de s'en servir.

---

## 0. Ce que « 1.0 » veut dire

Le SDK doit être **la couche de confiance entre les API de Gallica et les programmes qui les consomment** : notebooks, chaînes de traitement, serveurs MCP. La 1.0 garantit cinq choses.

1. **Rien n'est déclaré réussi sans preuve.** Chaque donnée rendue porte le résultat de sa validation et un statut d'identité : vérifiée, invérifiable ou contradictoire.
2. **L'absence, la restriction et l'échec sont distincts.** Une vue sans OCR, une vue inexistante, une vue dont l'accès est refusé et une panne ne se confondent jamais.
3. **Toute énumération dit si elle est complète** : résultats d'une recherche, fascicules d'une année, vues d'un document.
4. **Tout corpus est reproductible et explicable** : plan d'acquisition, réponses brutes, dérivés avec leur filiation, cohérence temporelle, rapport de complétude.
5. **La passerelle est ménagée de façon vérifiable.** Les quotas appliqués sont ceux publiés sur api.bnf.fr, cités avec leur date. Le limiteur tient réellement ses promesses et peut être partagé entre plusieurs processus d'une même machine.

**Périmètre.**

- Accès **anonyme** à la passerelle `openapi.bnf.fr`, points d'accès `1.0.0`. Pas de clé, pas de compte.
- IIIF Image et Presentation **v3** seulement. Les anciens points d'accès (`gallica.bnf.fr/services/…`, IIIF v2) sont hors périmètre.

**Hors périmètre de la 1.0.**

- Accès authentifié, s'il est proposé un jour par la passerelle.
- Moteur OCR, analyse linguistique, parseur bibliographique universel.
- Téléchargement de PDF et de flux audio ou vidéo. Ces documents sont **modélisés** (vues sonores, droits), pas téléchargés.
- Moissonnage OAI-PMH (OAI-NUM, OAI-CAT), SRU du catalogue général, SPARQL data.bnf.fr : d'autres services, d'autres règles.
- Le serveur MCP lui-même. Il vivra dans un paquet séparé, construit sur le registre d'opérations du SDK (chantier G).

---

## 1. Ce qui fonde la refonte

### 1.1 L'audit est exact sur les faits [observé]

Tous les défauts relevés se reproduisent :

- **Contenu non validé.** Le SDK accepte une fausse image (signature JPEG suivie de texte), `<alto/>`, un JSON d'erreur rendu comme texte OCR, un manifeste à canvas invalides, un score `NaN` et une largeur négative.
- **Identité supposée.** Une notice sans ARK reçoit l'ARK demandé.
- **Recherche.** `search_all` ne voit pas les doublons non adjacents.
- **Limiteur.** Il ne réserve pas les octets avant le transfert, laisse partir des créneaux déjà réservés pendant une pause et raccourcit le `Retry-After` du serveur.
- **Corpus.** Une reprise depuis une autre `base_url` se fait sans aucune requête. Une pagination en Latin-1 est réencodée et donne du mojibake.

### 1.2 Défauts que l'audit ne relève pas [observé]

- **La documentation promet plus que le code.** `docs/quotas.md` annonce « image pour une image » et « notice du document demandé et non d'un autre », ce que le code ne vérifie pas.
- **`source_url` est reconstruite** à partir des routes : ce n'est pas l'URL effectivement servie.
- **Les documents sonores sont rejetés** : la pagination exige `nbVueImages ≥ 1`.
- **Le texte ignore le `Content-Type`** : une réponse `text/html` qui ne commence pas par `<html` est acceptée.

### 1.3 Écarts avec les quotas publiés [doc] [observé]

| Opération | Quota publié (requêtes/min/IP) | SDK au commit `bbd2c55` | Écart |
|---|---:|---|---|
| Plafond global | 150 | 60 (1 s) | prudent |
| SRU | 10 | ≈ 9,2 (`search`, partagé avec Categories) | prudent, mais SRU et Categories ont deux enveloppes distinctes |
| Categories | 10 | partagé avec SRU | prudent |
| Images précalculées (4 tailles, une enveloppe) | 50 | 48 | prudent |
| Texte brut du document | 6 | ≈ 5,7 | prudent ; service **déprécié** [doc] |
| Texte brut d'une vue | 20 | ≈ 19,4 | prudent |
| `RequestDigitalElement` (ALTO) | 6 | ≈ 5,7 | prudent |
| IIIF Presentation, **par ressource** (manifeste, `toc.json`, `supplementing.json`, `alto.xml`, `olr.xml`, EPUB, DAISY) | 5 | **non limité** (60 via le global) | **dépassement possible ×12** |
| IIIF Image, transformation | 100 | non limité (60 via le global) | conforme par accident |
| IIIF Image, `info.json` | 100 | non limité (60 via le global) | conforme par accident |
| IIIF Image, volume | 15 Mo/min (unités décimales [doc]) | 15 Mio/min | **+4,9 %** |
| OAIRecord, Pagination, Toc, Issues, ContentSearch | pas de quota propre, plafond global | global | conforme |

Le plafond global est **commun à l'adresse IP publique** : tous les utilisateurs d'un laboratoire derrière la même IP partagent 150 requêtes par minute [doc]. Le SDK ne peut pas voir les autres consommateurs. Il doit donc permettre de n'utiliser qu'une fraction du plafond, et réagir à un 429 en ralentissant tout le processus.

### 1.4 Limites d'IIIF Image [doc]

- Largeur et hauteur rendues plafonnées à **1 500 px**, avec réduction proportionnelle au-delà.
- `pct:n` plafonné à **50 %**. `max` est traité comme `pct:50`.
- `full/max/0/default.jpg` ne garantit donc **pas** la résolution native : il faut vérifier les dimensions reçues.

Conséquence pour le SDK : avant chaque requête, il calcule la taille qu'il **attend** en appliquant ces règles, puis il vérifie la taille **reçue**. Une région découpée dans l'image reste exprimée dans le repère de l'image pleine : les coordonnées ALTO se convertissent donc en région IIIF sans perte. Seule la taille rendue est plafonnée.

À mesurer : ce que `info.json` déclare (`maxWidth`, `maxHeight`, `maxArea`) une fois ces limites appliquées [à mesurer]. Dans la réponse enregistrée (`tests/fixtures/gateway/iiif_info.json`), `info.json` déclare les dimensions natives (`maxWidth` = `width`), ce qui ne reflète pas le plafond de 1 500 px. Le SDK ne doit donc pas se fier à `info.json` pour prévoir la taille rendue.

### 1.5 Ce que l'API fournit et que le SDK jette [observé]

C'est le point central de la refonte : les réponses contiennent déjà de quoi **vérifier l'identité, les dimensions et les versions**. Le SDK n'en tire presque rien.

| Service | Signal présent dans la réponse | Usage dans la 1.0 |
|---|---|---|
| OAIRecord | `header/identifier` = `oai:bnf.fr:gallica/ark:/12148/<ark>` ; `datestamp` ; `setSpec` ; `typedoc` ; `provenance` ; `nqamoyen` ; `first_indexation_date` ; `dc:relation` (notice du catalogue `cb…`) ; `dc:format` (« Nombre total de vues : n ») | identité ; version de la notice ; typologie ; lien vers le catalogue ; contrôle croisé du nombre de vues |
| Pagination | `structure/idUPN` = ARK ; `image_width`, `image_height` par vue ; `nbVueAudio` | identité ; dimensions de référence de chaque vue ; vues sonores |
| ALTO | `alto/@ID="alto.<n>"` (partie numérique de l'ARK) ; `fileName` `000000NN.tif` ; `Page/@ID="PAG_000000NN"` ; `Page/@WIDTH,HEIGHT` ; `MeasurementUnit` ; `processingDateTime` | identité du document (partielle) et de la vue ; repère des coordonnées ; **date de l'OCR comme indice de version** |
| ALTO : piège | `Page/@PHYSICAL_IMG_NR` vaut `1` pour la vue 10 | **ne jamais** s'en servir pour identifier la vue |
| `info.json` | `id` se termine par `/ark:/12148/<ark>/f<n>` ; `width`, `height` ; `preferredFormats` (`webp`, `jpg`) | identité ; dimensions natives |
| Manifeste v3 | `id` contient l'ARK ; canvas `…/<ark>/f<n>/canvas` avec `width`, `height` ; `rights` (URI RightsStatements) ; `requiredStatement` (mention de source) ; `provider` ; `behavior` ; `structures` ; `seeAlso` (notice OAI) ; par canvas : `seeAlso` vers `f<n>/alto.xml` et `annotations` vers `supplementing.json` | identité ; cohérence avec la pagination ; droits et attribution ; découverte de l'ALTO |
| ContentSearch | `p_id` `PAG_<n>` ; `altoidstring` `PAG_000000NN_ST…` ; `p_width`, `p_height` | rattachement à la vue ; lien vers les mots de l'ALTO ; bornes des coordonnées |
| Issues | `@parentArk="<cb…>/date"` ; `@date` | identité du périodique et de l'année |
| Table des matières (TEI) | `text/@id="tdm.<n>"` ; `xref` vers les vues | identité partielle ; renvois vers les vues |
| SRU | `extraRecordData/uri` (l'ARK) ; `typedoc` ; `nqamoyen` ; `recordPosition` ; `nextRecordPosition` ; `numberOfRecordsDecollapser` ≠ `numberOfRecords` | identité de chaque résultat ; contrôle de position ; **regroupement** (`collapsing` [doc]) à rendre explicite |
| SRU : pièges | `recordIdentifier` vaut littéralement `ark` ; `recordPosition` commence à 0 alors que `startRecord` commence à 1 | anomalies à documenter, à ne pas utiliser naïvement |

**Concordance observée** sur `bpt6k5738219s`, vue 10 : pagination, `Page` ALTO, `info.json` et canvas du manifeste donnent les mêmes dimensions (1252 × 2103). Il faut le vérifier sur tout le banc documentaire (A3).

**Encodage de l'ALTO selon la route [observé].**

- `RequestDigitalElement` sert de l'UTF-8 déclaré ISO-8859-1 (cas que corrige `fix_declared_encoding`).
- `…/f<n>/alto.xml` (IIIF Presentation) sert du **vrai** ISO-8859-1, déclaré comme tel dans le `Content-Type` et le prologue XML.

Il faut donc conserver les octets bruts et enregistrer chaque transformation.

### 1.6 Codes HTTP [doc]

| Code | Sens publié | Traitement 1.0 |
|---|---|---|
| 303 | redirection vers une ressource de substitution, notamment un autre ARK | `REDIRECTED`, ARK cible lu dans `Location` |
| 400 | requête invalide | erreur de requête, sans nouvelle tentative |
| 403 | accès refusé | `RESTRICTED`, cause non déterminée ; **jamais** assimilé à un quota [doc] |
| 404 | ressource introuvable | `ABSENT` |
| 410 | ressource retirée de Gallica | `WITHDRAWN` |
| 429 | limitation de consommation, **pas** une absence [doc] | pause partagée, `Retry-After` respecté en entier |
| 500, 502, 504 | erreurs serveur et passerelle | réessayable (sauf erreur de requête SRU, voir E1) |

Une requête SRU invalide arrive en **HTTP 500** avec un corps JSON `{"status", "error", "message", "reference"}` [observé]. Le SDK la reconnaît et lève une erreur de requête sans nouvelle tentative.

---

## 2. Principes directeurs

| # | Principe | Conséquence concrète |
|---|---|---|
| P1 | **Brut d'abord, dérivés ensuite** | Toute réponse est capturée telle quelle : octets, en-têtes, URL finale, statut. Les objets typés et les fichiers normalisés sont des dérivés liés au brut par une transformation nommée et versionnée |
| P2 | **Preuve d'identité explicite** | Chaque résultat porte `identity: VERIFIED | UNVERIFIABLE | CONTRADICTED | REDIRECTED` avec les signaux utilisés. `CONTRADICTED` lève toujours une erreur ; `UNVERIFIABLE` est signalé, et refusé en mode strict |
| P3 | **Issues typées, jamais d'échec silencieux** | `Outcome` = `OBTAINED`, `EMPTY` (pas d'OCR), `ABSENT`, `RESTRICTED`, `WITHDRAWN`, `UNAVAILABLE` (temporaire), `INVALID` (validation), `FAILED` (permanent) |
| P4 | **Complétude déclarée** | Toute énumération rend un rapport : attendu, obtenu, anomalies, statut |
| P5 | **Contrats versionnés par service** | Un descripteur par service, lié au segment de version du point d'accès (`1.0.0`). Un changement de réponse est détecté par les tests de contrat et le rapport de dérive (A4) |
| P6 | **Politesse vérifiable** | Les quotas sont une donnée datée et sourcée (api.bnf.fr). Le limiteur est prouvé par des tests déterministes et peut être partagé entre processus |
| P7 | **Une seule source de vérité pour les opérations** | Un registre génère l'API Python, la CLI, les JSON Schema, les descripteurs d'outils et la documentation de référence |
| P8 | **Cœur sans entrées-sorties** | Parseurs, validateurs et règles d'identité sont des fonctions pures, testables sans réseau. Les transports synchrone et asynchrone partagent les mêmes descripteurs |
| P9 | **Sobriété** | Seule dépendance obligatoire : `httpx`. Le reste en extras optionnels (`imaging` pour Pillow, `redis` pour un limiteur partagé entre machines) |

---

## 3. Architecture cible

La façade publique (`Gallica`, `Document`, `Corpus`) est conservée ; l'intérieur est réorganisé en couches **à dépendances descendantes uniquement**, vérifiées en CI par `import-linter`.

```
gallica/
  ids/            ArkName, ResourceRef (ARK + vue, format, /date…), caractère de vérification
  model/          modèle documentaire typé, immuable : Document, View, Periodical, Issue, Rights,
                  DublinCore, Alto*, Region/CoordinateSpace, Iiif*, SearchHit, Evidence
  formats/        parseurs purs (bytes → modèle + rapport de validation) : oai, sru, pagination,
                  tei_toc, issues, alto, iiif_presentation, iiif_image_info, content_search,
                  texte_brut, image_header
  identity/       règles d'identité par service → IdentityEvidence
  validation/     règles de contenu : image, ALTO, texte, JSON strict, nombres finis, géométrie
  services/       un descripteur par service : route, paramètres, enveloppe de quota,
                  format attendu, parseur, extracteur d'identité
  http/           transport sync/async, capture brute (RawResponse), nouvelles tentatives,
                  journalisation structurée
  policy/         quotas publiés (fichier de données daté), limiteur et backends
  provenance/     activités, entités, dérivations (modèle inspiré de PROV-O)
  corpus/         plan → exécution → stockage (blobs adressés par contenu + index SQLite) → exports
  ops/            registre des opérations → façade, CLI, JSON Schema, descripteurs d'outils, estimation
  client.py       façade Gallica / AsyncGallica
  cli.py          généré depuis ops/
```

Règles :

- `formats`, `identity`, `validation`, `model` et `ids` n'importent **ni** `httpx` **ni** `http/`.
- `services` relie un format à une route, sans logique réseau.
- `corpus` ne passe que par `services` : aucune URL construite à la main (suppression de la duplication actuelle entre `agent.py` et `corpus.py`).

Chaque décision structurante fait l'objet d'un ADR (`docs/adr/NNNN-*.md`).

---

## 4. Chantiers

Chaque chantier indique ses tests d'acceptation.

### A. Bancs d'essai, avant toute correction

**A1. Banc adversarial** (`tests/adversarial/`). Un cas par défaut connu, d'abord marqué `xfail(strict=True)`, puis basculé quand la correction arrive.

| Domaine | Cas |
|---|---|
| Image | `image/jpeg` contenant du texte ; JSON en `image/png` ; JPEG sans marqueur EOI ; dimensions reçues ≠ dimensions attendues après plafonnement ; PNG reçu pour `.jpg` |
| ALTO | `<alto/>` ; espace de noms inconnu ; `fileName` ou `Page/@ID` d'une autre vue ; `@ID` d'un autre document ; mots hors de la page ; Latin-1 réel ; UTF-8 déclaré Latin-1 |
| Texte | JSON d'erreur en HTTP 200 ; XML d'erreur ; `text/html` sans `<html` ; Latin-1 sans charset |
| Identité | notice sans ARK ; notice d'un autre ARK ; `idUPN` différent ; `info.json` d'une autre vue ; manifeste d'un autre document ; `parentArk` différent |
| SRU | répétition non adjacente ; total stable mais résultats modifiés ; `recordPosition` discontinu ; total changé en fin de parcours ; résultat sans `uri` |
| IIIF | `items` = `[null, 42, "texte"]` ; canvas sans dimensions ; canvas d'un autre ARK ; nombre de canvas ≠ `nbVueImages` |
| ContentSearch | coordonnées négatives ; score `NaN` ou `inf` ; `p_id` d'une autre vue ; boîte hors de la page |
| Pagination | `ordre` dupliqué ; trou dans la séquence ; nombre de pages ≠ `nbVueImages` ; document sonore seul |
| Transport | 429 avec réservations concurrentes ; `Retry-After` supérieur au temps d'attente accepté ; `Retry-After` en date HTTP ; budget d'octets avec trois fils ; 403 d'accès refusé et 403 de blocage anti-robot |
| Corpus | reprise depuis une autre passerelle ; OCR modifié entre deux exécutions ; pagination modifiée ; interruption à chaque étape d'écriture |

**A2. Tests génératifs et mutation.**

- Hypothesis sur tous les parseurs : toute entrée donne un modèle valide ou une `GallicaResponseError`, jamais une autre exception ; les nombres non finis sont toujours rejetés.
- Mutation testing (`mutmut`) sur `formats`, `identity` et `validation` : score cible **≥ 80 %**.
- Tests de concurrence déterministes du limiteur : horloge simulée, ordonnancement des fils contrôlé.
- Tests d'interruption du corpus : un sous-processus tué par `SIGKILL` à un point tiré au hasard, sur des centaines de tirages. Invariant : index et blobs cohérents, reprise qui termine.

**A3. Banc documentaire de référence** (environ 60 documents du domaine public, liste versionnée `bench/documents.csv`), tiré de Gallica par strates via le SRU et complété à la main pour les cas rares.

| Strate | À couvrir |
|---|---|
| Monographies imprimées | avec OCR, sans OCR, OCR partiel, microfilm |
| Presse | fascicule simple, fascicule avec OLR, grand format, plusieurs fascicules le même jour |
| Manuscrits | codex, rouleau |
| Images | photographie, estampe, album, carte |
| Musique et audiovisuel | partition, enregistrement sonore, vidéo |
| Droits | document d'un partenaire, document dont l'accès anonyme est refusé (403) |
| Structure | multivolume, table des matières, vues de reliure, planches |
| Cas limites | plus de 1 000 vues, ARK redirigé (303), ressource retirée (410), ARK inconnu |

Pour chaque document, le banc consigne les **issues attendues** de chaque artefact et de chaque vue : c'est l'oracle des tests en ligne.

**A4. Fixtures et détection de dérive.**

- La capture (`scripts/capture_gateway_fixtures.py`, avec `PROVENANCE.json`) est étendue au banc.
- Un job mensuel recapture tout depuis GitHub Actions et produit un **rapport de dérive** : champ apparu ou disparu, encodage, statut, dimensions. On apprend ainsi un changement d'API avant les utilisateurs.
- Un job de **mesure** vérifie les comportements publiés (plafond de 1 500 px, `max` = `pct:50`, présence et format de `Retry-After`) depuis un réseau public, en quelques requêtes espacées.

**Sortie de A :** tous les cas existent et échouent pour la bonne raison ; le banc et ses oracles sont relus par une personne qui connaît les collections.

---

### B. Transport et politesse

**B1. Capture brute.** `RawResponse` conserve octets, en-têtes, statut, URL demandée, URL finale, redirections, durée, taille, horodatage UTC, et la `reference` des corps d'erreur JSON. Tous les parseurs partent de là ; le corpus stocke ce brut.

**B2. Erreurs et issues.** Application de la table du § 1.6. Le corps d'erreur de la passerelle est toujours capturé et sa `reference` exposée, pour pouvoir la citer à `api@bnf.fr`.

**B3. Limiteur v2.**

- **Admission au moment de l'envoi.** `acquire()` réserve un créneau, dort, puis **revalide** juste avant l'envoi : époque de pause, budget, quota. `cooldown()` incrémente une époque qui invalide toutes les réservations en attente. Propriété testée : **aucune requête n'est envoyée pendant une pause**.
- **Budget d'octets réservé avant le transfert** : estimation (taille attendue × facteur appris, ou `Content-Length`), régularisée après le transfert. Les transferts en cours comptent. Propriété : le dépassement est borné par l'erreur d'estimation d'**une** réponse, quel que soit le nombre de fils.
- **`Retry-After`** lu en secondes **ou** en date HTTP. Deux notions séparées : `server_not_before` (toujours appliqué en entier à la pause partagée) et `max_block` (le temps que l'appelant accepte d'attendre ; au-delà, l'erreur porte `not_before`).
- Fenêtre de quota glissante d'une minute, plus stricte qu'une fenêtre fixe ; elle reste correcte quelle que soit la fenêtre réelle de la passerelle, qui n'est pas documentée.

**B4. Quotas comme donnée.**

- `policy/gallica-openapi-2026-12.toml` reprend, pour chaque opération, la valeur publiée, l'enveloppe, la **source** (URL api.bnf.fr) et la date de relevé.
- Chaque opération a sa propre enveloppe, conformément au § 1.3 : SRU et Categories séparés ; sept enveloppes IIIF Presentation ; `info.json` et transformations IIIF séparés ; volume IIIF en **octets décimaux** (15 000 000).
- Le SDK applique par défaut **90 %** de chaque valeur publiée (`gallica.quotas.intervals_for(share)`), pour absorber le décalage de synchronisation des compteurs signalé par la documentation, la requête de plus qu'un espacement régulier peut placer dans une fenêtre d'une minute, et laisser de la place aux autres utilisateurs de l'IP. La fraction est réglable, jamais au-delà de 100 %.
- Un test refuse une politique sans source ni date. Le CHANGELOG signale tout changement de politique.

**B5. Partage entre processus.** Un protocole `LimiterBackend` (`reserve`, `commit`, `cooldown`, `epoch`) avec trois implémentations testées par le même jeu de propriétés : en mémoire (défaut), fichier SQLite verrouillé (plusieurs processus sur une machine, sans dépendance), Redis (extra, plusieurs machines derrière une même IP de sortie).

**B6. Coût des images.**

- Le SDK calcule la taille attendue (plafond de 1 500 px et de 50 %) et refuse, avant toute requête, une taille impossible à obtenir.
- `estimate()` prévoit le volume en octets à partir d'un poids moyen par taille, appris sur le banc.
- Les images précalculées (`thumbnail`, `lowres`, `medres`, `highres`, une seule enveloppe de 50 requêtes/min [doc]) sont présentées comme l'alternative économique quand une taille prédéfinie suffit [doc]. Leurs dimensions ne sont pas publiées : le SDK les **mesure** et les rend, sans les promettre [à mesurer].
- La documentation rappelle que les collectes massives relèvent d'autres dispositifs (OAI-PMH, jeux de données, accompagnement) [doc] et invite à écrire à `api@bnf.fr`.

**B7. Asynchrone.** `AsyncGallica`, sur les mêmes descripteurs et le même backend de limiteur.

**Sortie de B :** propriétés du limiteur au vert sur les trois backends ; politique de quotas conforme à api.bnf.fr à la date de publication ; mesures A4 au vert.

---

### C. Validation du contenu et identité

**C1. Statut d'identité.** Tout validateur reçoit l'attendu (ARK, vue, type, paramètres) et rend `IdentityEvidence(status, signals)`. Par défaut, `CONTRADICTED` lève une erreur et `UNVERIFIABLE` est signalé. En mode strict (`Gallica(strict=True)`, profil « scientifique » du corpus), `UNVERIFIABLE` lève une erreur, sauf pour les types invérifiables par nature (texte brut, octets d'image).

| Artefact | VERIFIED si | UNVERIFIABLE si | CONTRADICTED si |
|---|---|---|---|
| Notice OAI | `header/identifier` ou `dc:identifier` contient l'ARK | aucun ARK | autre ARK |
| Pagination | `idUPN` = ARK | `idUPN` absent | `idUPN` ≠ ARK |
| ALTO | `fileName` ou `Page/@ID` = vue **et** `@ID` compatible avec l'ARK | signaux absents | autre vue ou autre document |
| `info.json` | `id` se termine par `ark:/12148/<ark>/f<n>` | `id` absent | autre ARK ou autre vue |
| Manifeste | `id` contient l'ARK, canvas `…/<ark>/f<n>/canvas` | — | autre ARK |
| ContentSearch | `p_id` = vue demandée ; préfixe des `altoidstring` cohérent | mode occurrences | autre vue |
| Issues | `parentArk` = `<ark>/date` et `date` = année | — | autre |
| Texte brut | — | toujours | — |
| Image | dimensions décodées = dimensions attendues | — | dimensions incompatibles |

Le motif `alto.<n>` doit être vérifié sur tous les préfixes d'ARK du banc [à mesurer].

Recommandation documentée : **pour un travail scientifique, prendre le texte de l'ALTO** (identifiable, localisé, daté) plutôt que le texte brut. Le SDK fournit `alto.text()`, avec gestion des césures (`HYP`, `SUBS_CONTENT`).

**C2. Images.** Signature vérifiée **toujours**, quel que soit le `Content-Type`, et conforme au format demandé. En-têtes lus sans dépendance (JPEG, PNG, WebP) pour les dimensions. Contrôle du marqueur de fin (image tronquée). Décodage complet optionnel (extra `imaging`), activé en mode strict.

**C3. ALTO.** Espaces de noms admis : `http://bibnum.bnf.fr/ns/alto_prod` et les espaces ALTO de la Library of Congress v1 à v4. Exactement une `Page` aux `WIDTH`, `HEIGHT` entiers positifs ; `ID` uniques ; coordonnées non négatives et contenues dans la page (tolérance réglable) ; `WC` entre 0 et 1. Résumé rendu : unité, dimensions, logiciel et date d'OCR, nombres de blocs, lignes, mots, distribution des `WC`.

**C4. Texte.** `Content-Type` `text/plain` exigé ; JSON, XML et HTML rejetés d'après l'en-tête **et** le contenu. Décodage strict avec le charset déclaré, sinon règle documentée (UTF-8 strict, puis CP1252) dont le choix est consigné. Aucun caractère de remplacement silencieux. Les séparateurs `<escape><br/></escape>` du texte par vue [doc] sont convertis par une transformation nommée.

**C5. Données structurées.** JSON lu en refusant `NaN` et `Infinity` ; plages vérifiées (`nqamoyen` entre 0 et 100, scores finis, dimensions et coordonnées entières non négatives). Pagination : `ordre` unique et contigu, dimensions positives, document sonore accepté. Manifeste : chaque élément de `items` est un `Canvas` avec `id`, `width`, `height`.

**C6. Encodages.** Brut conservé ; dérivé canonique en UTF-8 avec une déclaration XML réécrite de façon cohérente. `fix_declared_encoding` devient une transformation nommée et versionnée.

**Sortie de C :** banc adversarial au vert ; mutation ≥ 80 % ; sur le banc documentaire, 100 % des artefacts porteurs d'un signal sont `VERIFIED`.

---

### D. Modèle documentaire

**D1. Identifiants.** `ArkName` validé, avec contrôle du caractère de vérification NOID quand il est présent [à mesurer sur le banc]. `ResourceRef` analysé et resérialisé **sans perte** : ARK plus qualificatif (`f10`, `f1n10`, `.item`, `.texteBrut`, `.thumbnail`, `/date`, `/date1840`). `normalize_ark()` reste un raccourci. `Gallica.resolve(url)` transforme un lien Gallica en objet adapté.

**D2. Typologie et agrégats.** `DocumentType` avec un vocabulaire contrôlé tiré de `typedoc` et `setSpec`, valeur brute conservée. `Periodical` (`cb…/date`) contient des `Issue`, plusieurs fascicules par jour pris en charge. Relations : multivolume, notice du catalogue (`CatalogueRef` vers catalogue.bnf.fr et data.bnf.fr, sans requête supplémentaire).

**D3. Vues.** `View(number, kind=image|audio, label, width, height)` remplace `Page` (alias déprécié pendant deux versions mineures). La liste des vues vient de la pagination, contrôlée par le manifeste ; l'accès est évalué **par vue**.

**D4. Droits et attribution.** `Rights` contient `dc:rights`, l'URI RightsStatements du manifeste, `requiredStatement` et `provider`. Les exports reprennent toujours la mention de source du manifeste. La documentation rappelle que l'accès technique ne vaut pas autorisation de réutilisation [doc] et renvoie aux conditions d'utilisation de Gallica.

**D5. Métadonnées.** `DublinCoreRecord` réellement immuable. Champs complémentaires typés : `nqamoyen`, `typedoc`, `provenance`, `first_indexation_date`, `datestamp`. **Dates distinctes** : publication (`dc:date` brut et forme analysée), mise en ligne (première indexation), modification de la notice (`datestamp`), OCR (`processingDateTime`).

**D6. Géométrie et preuve documentaire.** `CoordinateSpace(unit, width, height)` et `Region(x, y, w, h, space)`. Conversions ALTO → région IIIF de l'image pleine → `canvas#xywh`, avec facteur d'échelle calculé depuis le canvas ou `info.json` et refus si les rapports d'aspect divergent. `Evidence` rassemble référence, vue, région, texte exact, ID ALTO, permalien `f<n>.item`, URL de la région IIIF, statut d'identité et date de récupération : c'est l'objet que rendent la recherche dans le texte et l'extraction d'illustrations.

---

### E. Services, un par un

| # | Service | Travail 1.0 |
|---|---|---|
| E1 | SRU | XML brut de chaque notice, `recordPosition`, `extraRecordData` typé, `uri` comme identité. Exposer les deux totaux et le paramètre `collapsing` [doc] ; valeurs admises et limite de pagination profonde [à mesurer]. `maximumRecords` ≤ 50 [doc]. Paramètres identiques sur tout un parcours [doc]. Requête invalide (HTTP 500 JSON) : erreur sans nouvelle tentative |
| E2 | Parcours exhaustif | voir ci-dessous |
| E3 | Categories | Enveloppe propre ; usage pour découper les requêtes |
| E4 | OAIRecord | Analyse complète (§ 1.5), identité C1, 303 et 410 |
| E5 | Pagination | Dimensions, audio, contrôles C5 |
| E6 | Table des matières | TEI analysée en entrées avec leurs vues cibles ; `structure/toc.json` IIIF |
| E7 | ContentSearch | Occurrences et positions (paramètre `page` [doc]) ; résultats rendus en `Evidence` |
| E8 | IIIF Presentation | Modèle typé v3 (Manifest, Canvas, AnnotationPage, Annotation, Range) ; `supplementing.json` ; `olr.xml` (METS) ; une enveloppe par ressource |
| E9 | IIIF Image | Paramètres complets (région, taille, rotation, qualité, format), taille attendue calculée selon les limites publiées, dimensions reçues vérifiées. `view.crop(region)`, `alto_block.image()` |
| E10 | Images précalculées | Quatre tailles, une enveloppe ; dimensions mesurées et rendues |
| E11 | ALTO | Deux routes (`RequestDigitalElement`, `f<n>/alto.xml`), avec leurs encodages respectifs. Un test du banc vérifie que les deux donnent les mêmes `String` après décodage |
| E12 | Texte brut | Par vue : route recommandée. Document entier : marqué **déprécié** [doc] (`DeprecationWarning`), invérifiable |
| E13 | Fascicules | Contrôle de `parentArk`, paramètre `date` [doc] |

**Parcours exhaustif (E2).** `search_all()` rend un itérateur muni d'un `.report` une fois épuisé : requête, horodatages, total au début et à la fin, anomalies, statut.

- Déduplication **globale** par `uri` (de l'ordre de 10 Mo pour 100 000 résultats).
- Continuité de `recordPosition` contrôlée ; total recompté en fin de parcours.
- Statuts : `COMPLETE`, `COMPLETE_WITH_DRIFT`, `INCOMPLETE` (erreur en mode strict).
- `harvest(query)` : variante persistante qui écrit dans un corpus et reprend.
- Découpage par facettes (Categories) pour garder chaque partition petite et stable, avec contrôle que la somme des partitions égale le total.

---

### F. Corpus

**F1. Plan d'acquisition** (`CorpusPlan`, fichier versionné et haché → `plan_id`) : sélection (CQL et/ou ARK, critères explicites), rapport de recherche E2, artefacts et politique de vues, politique d'images, profil de rigueur, passerelle, version du SDK, politique de quotas.

**F2. Exécution.** `run_id` (UUIDv7) ; chaque requête est une activité, chaque réponse brute une entité, chaque dérivé une dérivation (transformation, version, entrée, sortie).

**F3. Stockage.** Blobs adressés par contenu (`blobs/sha256/…`) ; index SQLite en mode WAL ; journal JSONL conservé en ajout seul pour l'audit ; arborescence lisible `documents/<ark>/views/<n>/…` matérialisée à la demande.

**F4. Empreinte et reprise.** L'empreinte comprend la version du contrat d'artefact, l'ARK, le type, les paramètres et la passerelle. Un artefact n'est réutilisé que si l'empreinte est égale, le blob intègre, le brut **revalidé localement** par la version courante des validateurs, et la politique de fraîcheur satisfaite (`max_age`, ou `revalidate="if-changed"` qui interroge à peu de frais le `datestamp` OAI et la pagination).

**F5. Cohérence temporelle.** Par document : fenêtre de récupération et indices de version (`datestamp`, `processingDateTime`, et `ETag`/`Last-Modified` s'ils sont servis [à mesurer]). Statut `CONSISTENT`, `MIXED` ou `UNKNOWN` dans le rapport et les exports.

**F6. Rapport de complétude.** Attendu contre obtenu, par document, vue et type, avec les issues P3. `gallica corpus status` l'affiche sans réseau.

**F7. Passage à l'échelle.** Mémoire en O(1) par artefact ; vérification d'intégrité en flux. Cible : **1 million d'artefacts**, reprise sans réseau en moins de 10 min et moins de 500 Mo de RAM, mesurée en CI de nuit sur un corpus synthétique.

**F8. Exports.** RO-Crate 1.1 (dépôt dans un entrepôt de données de recherche), BagIt (fixité), Parquet ou CSV. Droits et mention de source par document dans tous les exports.

**F9. Migration.** `gallica corpus migrate` importe les corpus actuels ; leurs artefacts sont marqués `UNVERIFIABLE (legacy)` puis revalidés localement.

---

### G. Registre d'opérations, CLI, agents

- **Registre unique** : identifiant, modèles d'entrée et de sortie (dataclasses → JSON Schema 2020-12), erreurs possibles, effets (nombre de requêtes, enveloppes consommées, écritures disque), garanties, idempotence, pagination.
- **Générés** : CLI (chaque commande nomme une opération ; la parité complète a été abandonnée le 12 décembre 2026, l'API Python faisant référence), `capabilities.json`, `docs/reference/`, descripteurs d'outils pour un serveur MCP. Un test échoue si une méthode publique n'est pas enregistrée.
- **Sortie machine de la CLI** : `{"ok": true, "data", "identity", "provenance", "warnings"}` ou `{"ok": false, "error": {"type", "message", "retryable", "status", "reference", "not_before"}}` ; codes de sortie documentés ; `--raw`.
- **Estimation** : `estimate(op, args)` donne requêtes, octets, durée sous la politique de quotas. `corpus.fetch(dry_run=True)` en dépend. Cela répond à la recommandation publiée de limiter les appels indirects générés par les outils et de journaliser la consommation par opération [doc].
- Pas de pydantic : dataclasses et générateur de schémas interne, validé en développement par `jsonschema`.

### H. Architecture interne et qualité

Couches et contrats `import-linter` ; suppression des URL dupliquées ; `mypy --strict` et `ruff` conservés ; surface publique versionnée (`api-surface.txt`) ; dépréciation sur deux versions mineures, avec avertissements testés ; ADR dans `docs/adr/`.

### I. Sécurité et exploitation

Dépendances de développement épinglées ; Dependabot ; `pip-audit` ; SBOM CycloneDX à chaque version ; attestations Sigstore (publication de confiance déjà en place) ; `SECURITY.md`. Journalisation standard, JSON optionnel. Aucune télémétrie. `User-Agent` portant la version du SDK et un identifiant d'application facultatif.

### J. Documentation

Structure Diátaxis (tutoriels, guides, référence générée, explications). Pages d'explication obligatoires :

1. Garanties et limites du SDK ;
2. Le modèle documentaire de Gallica (types, vues, droits, dates, regroupement du SRU) ;
3. Identité et provenance ;
4. Ménager Gallica : quotas publiés, coût des images, plafond partagé par IP, dispositifs adaptés aux collectes massives ;
5. Constituer un corpus citable (plan, complétude, cohérence, export, attribution).

**La documentation ne promet rien qu'un test ne prouve** : chaque garantie de la page 1 renvoie au test qui la démontre, et un script vérifie ces renvois. Documentation en français, puis en anglais.

---

## 5. Livraison

### 5.1 Numérotation

`1.0.0rc1` n'a été publiée que sur TestPyPI et la refonte casse l'API. On retire `rc1`, on passe le classifieur à `Development Status :: 4 - Beta`, on publie la refonte en préversions `0.9.0bN`, et on ne passe à `1.0.0rc` qu'une fois les contrats des phases 2 à 5 gelés.

### 5.2 Phases

Charges estimées pour une personne à temps plein assistée d'agents de code : ordre de grandeur, pas engagement.

| Phase | Contenu | Durée | Condition de sortie |
|---|---|---|---|
| 0. Cadrage | Politique de quotas alignée sur api.bnf.fr ; classifieur Beta ; ADR de base ; sélection du banc | 1 sem. | Quotas publiés appliqués |
| 1. Bancs | A1 à A4 | 2 sem. | Tous les cas adversariaux existent en `xfail` ; banc et oracles relus |
| 2. Socle | B, C ; couches `formats`, `identity`, `validation`, `http`, `policy` | 4 sem. | A1 et A2 au vert pour ces domaines |
| 3. Modèle et services | D, E (sauf E2) | 4 sem. | Banc documentaire traité avec les issues attendues |
| 4. Recherche et corpus | E2, F | 4 sem. | Interruptions au vert ; million d'artefacts ; RO-Crate validé par un outil tiers |
| 5. Contrats | G, H | 2 sem. | Parité CLI/Python ; schémas valides ; prototype de serveur MCP branché |
| 6. Durcissement | Mutation, performance, I, J, guide de migration | 2 sem. | Critères du § 6 atteints, sauf le pilote |
| 7. Pilote et RC | Au moins deux projets réels ; `1.0.0rc` ; quatre semaines de tests en ligne hebdomadaires sur le banc | 4 à 6 sem. | Aucun défaut bloquant ouvert ; retours intégrés |

Total : **environ 5 à 6 mois**.

---

## 6. Critères de sortie de la 1.0

**Qualité et preuve**

- [ ] Chaque point de l'audit et des § 1.2 à 1.4 est fermé ou accepté par un ADR motivé (§ 8). *Restent deux points du banc A3 : relecture de l'oracle, et un document à accès refusé à choisir à la main.*
- [x] Le banc adversarial passe ; aucun `xfail` ne reste.
- [x] Mutation ≥ 80 % sur `formats`, `identity`, `validation`. *99 % ; plancher CI à 95 %.*
- [x] Couverture des branches ≥ 90 % au total, ≥ 95 % sur ces trois modules. *Seuils appliqués par le job `coverage`.*
- [ ] Banc documentaire : 100 % des issues conformes à l'oracle ; notices, paginations, manifestes et `info.json` tous `VERIFIED` (l'ALTO et la table TEI ne portent que le numéro du document : `PARTIAL` au mieux) ; contrôles croisés entre services tous vrais ou expliqués. *10 décembre 2026, 47 documents : identités toutes `VERIFIED`, 370 contrôles croisés sur 373, les trois autres expliqués ([bench](../bench/README.md)). Reste la relecture de l'oracle par une personne.*

**Transport et politesse**

- [x] Propriétés du limiteur prouvées sur les trois backends. *Mémoire, SQLite, Redis (job `redis-backend`).*
- [x] Politique de quotas conforme à api.bnf.fr à la date de publication, source et date incluses.
- [x] Mesures A4 au vert depuis un réseau public. *Relevé du 9 décembre 2026 (quotas.md).*

**Corpus**

- [x] Tests d'interruption (≥ 500 tirages) sans état incohérent.
- [x] Million d'artefacts : reprise sans réseau, < 500 Mo de RAM ; état et exports dans la même mémoire. *Reprise : 45 Mo, chaque fichier et sa réponse d'origine relus et vérifiés. **La cible de 10 minutes n'est pas tenue partout** : de 198 à 899 s selon le runner GitHub (10 et 11 décembre 2026), surtout de l'attente du disque. La CI limite donc le temps processeur (400 s), qui dépend du SDK, et affiche la durée. État et exports : journal lu en flux, même mémoire à 20 000 et à 80 000 artefacts (moins de 50 Mo) ; workflow `scale`.*
- [x] Exports RO-Crate et BagIt validés par des outils tiers. *`bagit`, `rocrate-validator`.*

**Exploitation**

- [x] SBOM joint à chaque publication par le workflow, `pip-audit` propre, `SECURITY.md` à jour.
- [x] Documentation complète ; chaque garantie renvoie à un test qui échoue quand elle est rompue. *[garanties.md](garanties.md), job `guarantees`. Une panne est plantée pour chaque test cité.*
- [ ] Pilote mené sur au moins deux projets réels. *Dépend de personnes.*
- [ ] Gouvernance de publication décidée (§ 7). *Dépend de personnes.*

---

## 7. Décisions ouvertes

- **Gouvernance** : organisation de publication, nom du paquet, licence, mainteneurs, canal de support. Hors du périmètre technique de ce document.
- **Mesures sur l'API publique** (job A4, premier relevé le 9 décembre 2026, voir quotas.md) : *faites* — ce que déclare `info.json` (dimensions natives, sans plafond), en-têtes de version (absents sur Pagination), valeurs de `collapsing`, dimensions des images précalculées, arrondi de `max` (entier inférieur) ; *restent* — format de `Retry-After` (le job ne provoque jamais de 429), limite de pagination profonde du SRU, motif `alto.<n>` selon les préfixes d'ARK, présence du caractère de vérification NOID (banc documentaire A3).
- **Questions à `api@bnf.fr`**, si les mesures ne suffisent pas : définition de `nqamoyen` ; sens de `recordPosition` à partir de 0 ; existence d'un indice de ré-océrisation.

---

## 8. Traçabilité

État au 10 décembre 2026. Chaque test cité existe : `tests/test_guarantees.py` le vérifie.

| Point | Chantier | Test d'acceptation | État |
|---|---|---|---|
| Fausses images | C2 | A1 « Image » | fermé : `tests/adversarial/test_images.py::test_text_served_as_jpeg_is_rejected`, `tests/adversarial/test_images.py::test_truncated_jpeg_is_rejected` |
| ALTO non validé | C3, E11 | A1 « ALTO » | fermé : `tests/adversarial/test_alto.py::test_alto_of_another_document_is_rejected`, `tests/adversarial/test_alto.py::test_word_outside_the_page_is_rejected` |
| Identité supposée | C1 | A1 « Identité » | fermé : `tests/adversarial/test_identity.py::test_record_without_ark_is_not_attributed_the_requested_ark`, `tests/test_identity.py::test_strict_mode_refuses_what_cannot_be_verified` |
| Texte non validé | C4 | A1 « Texte » | fermé : `tests/adversarial/test_text.py::test_html_content_type_is_rejected`, `tests/adversarial/test_text.py::test_undeclared_latin1_is_decoded_without_replacement` |
| Budget d'octets post hoc | B3 | propriété « budget » | fermé : `tests/test_limiter_backends.py::test_transfers_under_way_count_against_the_byte_budget`, `tests/test_limiter_backends.py::test_one_reader_of_large_images_stays_under_the_published_budget` |
| Pause contournée | B3 | propriété « aucune requête pendant une pause » | fermé : `tests/adversarial/test_transport.py::test_a_request_already_waiting_does_not_leave_during_the_pause`, `tests/test_limiter_backends.py::test_a_pause_invalidates_waiting_reservations` |
| Quotas non conformes (§ 1.3) | B4 | test de la politique contre la table publiée | fermé : `tests/test_quotas.py::test_the_table_is_what_the_public_page_says`, `tests/test_quotas.py::test_default_pacing_never_exceeds_ninety_percent_of_a_published_quota` |
| `Retry-After` raccourci | B3 | A1 « Transport » | fermé : `tests/adversarial/test_transport.py::test_the_whole_retry_after_is_applied_to_the_shared_pause`, `tests/test_transport.py::test_a_shorter_pause_does_not_shorten_the_current_one` |
| Multi-processus | B5 | propriétés des backends | fermé (mémoire, SQLite, Redis ; ADR 0007) : `tests/test_limiter_backends.py::test_slots_respect_intervals_pauses_and_byte_budget`, `tests/test_limiter_backends.py::test_processes_share_the_limit` |
| Intégrité, authenticité, reproductibilité | C1, F2, F5 | rapport de cohérence | fermé : `tests/test_corpus.py::test_resume_refetches_missing_and_corrupted_files`, `tests/test_corpus_runs.py::test_status_compares_the_last_plan_with_the_directory`, `tests/test_corpus_freshness.py::test_temporal_status_across_runs` |
| Empreinte sans la source | F4 | A1 « Corpus » | fermé : `tests/test_corpus.py::test_a_journal_record_that_does_not_match_the_request_is_not_trusted`, `tests/adversarial/test_corpus.py::test_resume_from_another_gateway_fetches_again` |
| Incohérence temporelle | F5 | A1 « OCR modifié » | fermé : `tests/test_corpus_freshness.py::test_if_changed_reads_the_notice_and_fetches_a_changed_document_again`, `tests/test_corpus_freshness.py::test_temporal_status_across_runs` |
| Originaux et dérivés | P1, C6, F3 | A1 « Encodage » | fermé ; stockage sans blobs (ADR 0008) : `tests/test_corpus_format.py::test_every_response_is_kept_as_received`, `tests/test_gateway_fixtures.py::test_alto_declared_encoding_is_corrected` |
| Corpus comme entité | F1, F2 | `plan_id`, `run_id` | fermé : `tests/test_corpus_runs.py::test_plan_id_is_canonical`, `tests/test_corpus_runs.py::test_a_run_records_its_plan_and_its_end` |
| Échelle | F3, F7 | million d'artefacts | fermé : job CI `million-artifacts` (reprise en 198 à 899 s selon le disque, 45 Mo) ; `tests/test_corpus_index.py::test_scale_benchmark_runs_on_a_small_corpus` |
| Exhaustivité de la recherche | E2 | A1 « SRU » | fermé : `tests/test_sru_records.py::test_complete_walk_and_report`, `tests/test_sru_records.py::test_total_changed_at_the_end_is_drift`, `tests/adversarial/test_search.py::test_non_adjacent_repetition_is_detected` |
| Typologie et vues | D2, D3 | banc A3 | **en partie** : banc exécuté depuis GitHub Actions le 10 décembre 2026 (`tests/test_document_bench.py::test_observe_a_document_on_real_responses`) ; relecture humaine de l'oracle à faire |
| Qualificatifs d'ARK | D1 | aller-retour de `ResourceRef` | fermé : `tests/adversarial/test_model.py::test_view_reference_round_trips` |
| Dublin Core mutable | D5 | test d'immuabilité | fermé : `tests/adversarial/test_model.py::test_dublin_core_record_does_not_change_with_its_source` |
| IIIF (canvas, limites de taille) | E8, E9, D6 | A1 « IIIF », mesures A4 | fermé : `tests/adversarial/test_identity.py::test_manifest_with_invalid_canvases_is_rejected`, `tests/test_response_validation.py::test_image_scaled_down_to_the_published_limit_is_accepted` ; mesures A4 au vert (quotas.md) |
| ContentSearch | E7, C5, D6 | A1 « ContentSearch » | fermé : `tests/adversarial/test_structured.py::test_hit_on_another_view_is_rejected`, `tests/test_identity.py::test_content_search` |
| Architecture | § 3, H | `import-linter` | fermé : quatre contrats de couches dans `pyproject.toml`, vérifiés en CI |
| Agents et CLI | G | parité, schémas | fermé : `tests/test_cli.py::test_every_command_names_a_capability`, `tests/test_cli_schema.py::test_outputs_validate` |
| 1.0 prématurée | § 5.1 | classifieur Beta | fermé : `tests/test_release_validation.py::test_classifier_stays_beta_until_a_final_one_point_zero` |
| Documentation qui promet trop | J | renvois des garanties vers les tests | fermé : [garanties.md](garanties.md), `tests/test_guarantees.py::test_every_critical_guarantee_has_a_planted_fault` et le job `guarantees`, qui casse chaque garantie et vérifie que son test échoue |
| `source_url` reconstruite | B1, F4 | URL effective stockée | fermé : `tests/test_corpus.py::test_recorded_source_urls_are_the_urls_actually_requested` |
| Documents sonores | D3, C5 | banc A3 | fermé : `tests/adversarial/test_structured.py::test_sound_only_document_is_accepted` ; trois enregistrements du banc, canevas = vues et sons |
| 403 d'accès refusé | B2, D3 | banc A3 | **en partie** : `tests/test_transport.py::test_non_retryable_statuses_raise_typed_errors_immediately` ; 403 observés sur l'ALTO de disques et d'un fascicule ; un document entièrement refusé reste à choisir à la main |
| Texte brut du document déprécié | E12 | `DeprecationWarning` testé | fermé : `tests/test_response_validation.py::test_text_rejects_an_html_page_instead_of_plain_text`, `tests/test_cli.py::test_deprecation_warnings_are_reported` |

### 8.1 Seconde revue (10 décembre 2026)

Une relecture complète du code, des concepts et de la documentation, menée avant de figer l'API, a trouvé des défauts que la première traçabilité déclarait fermés. Chacun a son test :

| Défaut trouvé | Correction | Test |
|---|---|---|
| Redirections suivies sans contrôle | seulement vers la même ressource de la même passerelle | `tests/adversarial/test_redirections.py` |
| Une pause longue transformait le reste d'un corpus en échecs | `max_pause`, arrêt reprenable | `tests/test_corpus_pauses.py` |
| Un résultat de recherche ne gardait pas l'ARK du fascicule | `SearchRecord` | `tests/test_sru_records.py` |
| « Vérifié » disait trop | la preuve dit sa portée : document, numéro, vue | `tests/test_identity.py` |
| Réponses transformées avant d'être stockées | réponse reçue gardée à côté du dérivé | `tests/test_corpus_format.py::test_every_response_is_kept_as_received` |
| L'absence d'OCR passait pour une panne | absence typée | `tests/test_corpus_format.py::test_a_document_without_ocr_is_complete_once_every_service_agrees` |
| Un export incomplet ne le disait pas | phrase de complétude, échecs et absences exportés | `tests/test_export.py::test_the_bag_says_what_is_not_in_it` |
| `dc:rights` exporté comme mention de droits | droits du manifeste, séparés de la notice | `tests/test_export.py::test_rights_of_the_manifest` |
| Césures coupées dans le texte de l'ALTO | `AltoPage.text()` | `tests/test_alto_format.py` |
| Almanach annuel daté du 1er janvier | `Issue.precision` | `tests/test_periodical.py` |
| Renvois multiples d'une table perdus | `TocEntry.targets` | `tests/test_pagination_toc.py` |
| Une notice défectueuse rendait la page illisible | `SearchRecord.problem` | `tests/test_sru_records.py::test_a_walk_goes_on_past_a_bad_record_and_says_so` |
| Octets d'images comptés après coup | comptés d'avance | `tests/test_limiter_backends.py::test_transfers_under_way_count_against_the_byte_budget` |
| Aucun espacement entre deux commandes | état partagé | `tests/test_cli.py::test_commands_share_their_pacing` |
| Garanties dont le test ne prouvait rien | pannes plantées | `tests/test_guarantees.py::test_every_critical_guarantee_has_a_planted_fault` |
| Banc comparé à lui-même | contrôles croisés, tirage au hasard | `tests/test_document_bench.py::test_cross_checks_see_a_response_about_something_else` |

### 8.1 bis Troisième revue (11 décembre 2026)

Une nouvelle relecture indépendante, sur le code tenu pour terminé, a trouvé des défauts que la deuxième avait laissés ou que ses corrections avaient créés. Ce tableau se remplit à mesure qu'ils sont corrigés ; les critères du § 6 qu'ils touchent restent ouverts jusque-là.

| Défaut trouvé | Correction | Test |
|---|---|---|
| Une seule erreur 500, ou un accès refusé, faisait noter un document « sans OCR » pour de bon, et le corpus se disait complet | toutes les sources doivent être d'accord ; un refus est un échec | `tests/test_corpus_format.py::test_one_service_that_disagrees_is_enough_to_ask_for_the_ocr`, `tests/test_corpus_format.py::test_a_refused_access_is_not_an_absence` |
| Chemins tronqués dans `manifest.jsonl` quand le corpus est écrit dans `.` | chemins calculés depuis le répertoire du corpus | `tests/test_corpus.py::test_manifest_paths_are_relative_to_the_corpus` |
| `Retry-After: 0` : quatre requêtes de suite | jamais de relance immédiate | `tests/test_transport.py::test_the_gateway_is_never_asked_again_at_once` |
| Un certificat refusé était réessayé, et dit passager | erreur non réessayable | `tests/test_transport.py::test_a_refused_certificate_is_not_retried` |
| Un transfert de plus d'une minute pouvait effacer celui d'un autre processus | nom tiré au hasard | `tests/test_limiter_backends.py::test_a_long_transfer_does_not_erase_the_one_of_another_process` |
| La date d'un fascicule n'était pas comparée à son libellé | `Issue.problem` | `tests/test_periodical.py::test_a_day_that_contradicts_the_label_is_not_given` |
| Un fichier refusé depuis était exporté | l'export et l'état lisent les refus | `tests/test_export.py::test_a_file_refused_since_is_not_exported` |
| Un ALTO refusé était perdu | `GallicaResponseError.content` | `tests/adversarial/test_alto.py::test_a_refused_alto_can_still_be_read` |
| L'état et les exports gardaient tout le journal en mémoire (4 Go par million d'artefacts) | lecture en flux, `Corpus.status_iter` | `tests/test_corpus_index.py::test_reading_a_corpus_does_not_keep_it_in_memory` |

### 8.2 Prévu, et pas fait

Ces points du plan ne sont pas dans la 1.0. Aucun ne change l'API publiée : ils peuvent venir dans une 1.x.

- **Client asynchrone** (B7) : les quotas, pas les entrées-sorties, bornent le débit.
- **`estimate()`** (B6) : prévoir le volume d'un corpus avant de le demander.
- **Décodage complet des images** (C2, extra `imaging`) : le SDK lit la signature, les dimensions et le marqueur de fin.
- **Rotation et qualité IIIF** (E9) : régions, tailles et tuiles seulement. `alto_block.image()` s'écrit `page.image(region=Region.from_alto(…))`.
- **Politique de quotas en fichier TOML** (B4) : elle est dans `gallica.quotas`, avec sa source et sa date.
- **Résolution d'un ARK de catalogue** (`cb…` d'une notice bibliographique) vers son document numérisé : les liens `catalogue.bnf.fr` sont refusés plutôt que pris pour des documents de Gallica.

---

## 9. Ce qu'on garde

Python et `httpx` ; la façade orientée objets ; le typage strict ; les fixtures réelles avec `PROVENANCE.json` ; les tests en ligne espacés ; les écritures atomiques, `fsync` et le verrou de répertoire ; les exceptions typées et `retryable` ; `fix_declared_encoding` (en transformation tracée) ; la publication par tag avec Trusted Publishing ; la documentation générée.

## 10. Risques

| Risque | Parade |
|---|---|
| Les quotas publiés changent | Politique datée en fichier de données ; job A4 ; CHANGELOG |
| Un comportement publié n'est pas celui observé | Mesures A4 depuis un réseau public ; l'observé l'emporte côté client, l'écart est signalé à `api@bnf.fr` |
| La refonte dérive vers la sur-ingénierie | Couches peu nombreuses ; aucune abstraction sans deux implémentations ; revue des ADR |
| Charge sur Gallica pendant les tests | Tests en ligne espacés, banc limité, images précalculées ou de taille modeste |
| Dépendance à une seule personne | Mainteneurs supplémentaires avant la 1.0 (§ 7) |
