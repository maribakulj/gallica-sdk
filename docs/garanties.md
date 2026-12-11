# Garanties et leurs preuves

Chaque garantie du SDK renvoie ici au test qui la vérifie. Une promesse sans test n'est pas une garantie : elle n'apparaît pas dans cette page.

Citer un test ne suffit pas : il doit échouer quand la garantie est rompue. `scripts/planted_faults.py` casse exprès, dans une copie du SDK, le code qui tient chaque garantie, et vérifie que le test cité le voit. Il s'exécute en CI (job `guarantees`) ; `tests/test_guarantees.py` vérifie que chaque test cité ici a sa panne.

Les cas du banc adversarial (`tests/adversarial/`) donnent au SDK une réponse plausible mais fausse ; chacun est accompagné d'un cas témoin bâti sur une vraie réponse de la passerelle (`tests/fixtures/gateway`, provenance dans `PROVENANCE.json`).

## Réponses reçues

| Garantie | Preuve |
|---|---|
| Une image est reconnue à sa signature et à son en-tête, pas au `Content-Type` ; un fichier tronqué, du texte ou du JSON servi comme image sont refusés | `tests/adversarial/test_images.py::test_text_served_as_jpeg_is_rejected`, `tests/adversarial/test_images.py::test_jpeg_signature_followed_by_text_is_rejected`, `tests/adversarial/test_images.py::test_json_error_served_as_png_is_rejected`, `tests/adversarial/test_images.py::test_truncated_jpeg_is_rejected` |
| Une image a le format et la largeur demandés, sauf réduction au plafond publié de 1500 px | `tests/adversarial/test_images.py::test_png_received_for_a_jpg_request_is_rejected`, `tests/adversarial/test_images.py::test_image_of_another_width_is_rejected` |
| Un ALTO vide, d'un espace de noms inconnu, d'une autre vue, d'un autre document ou dont un mot sort de la page est refusé | `tests/adversarial/test_alto.py::test_empty_alto_is_rejected`, `tests/adversarial/test_alto.py::test_unknown_namespace_is_rejected`, `tests/adversarial/test_alto.py::test_alto_of_another_view_is_rejected`, `tests/adversarial/test_alto.py::test_alto_of_another_document_is_rejected`, `tests/adversarial/test_alto.py::test_word_outside_the_page_is_rejected` |
| Les deux routes ALTO donnent les mêmes mots | `tests/test_alto_format.py::test_both_alto_routes_give_the_same_words` |
| Une erreur JSON, XML ou HTML servie comme texte est refusée ; un texte en Latin-1 non déclaré est décodé sans caractère de remplacement | `tests/adversarial/test_text.py::test_json_error_is_rejected`, `tests/adversarial/test_text.py::test_xml_error_is_rejected`, `tests/adversarial/test_text.py::test_html_content_type_is_rejected`, `tests/adversarial/test_text.py::test_undeclared_latin1_is_decoded_without_replacement` |
| Un ALTO UTF-8 déclaré ISO-8859-1 est corrigé dans sa seule déclaration ; un vrai ISO-8859-1 est gardé tel quel | `tests/test_gateway_fixtures.py::test_alto_declared_encoding_is_corrected`, `tests/test_gateway_fixtures.py::test_iiif_alto_keeps_genuine_latin1` |
| ContentSearch : coordonnées négatives, boîte hors de la page, résultat d'une autre vue, score non numérique refusés | `tests/adversarial/test_structured.py::test_negative_coordinates_are_rejected`, `tests/adversarial/test_structured.py::test_box_outside_the_page_is_rejected`, `tests/adversarial/test_structured.py::test_hit_on_another_view_is_rejected`, `tests/adversarial/test_structured.py::test_nan_score_is_rejected` |
| Pagination dont les rangs et les comptes se contredisent : aucun numéro de page n'est attribué à une vue, l'anomalie est dite, le document reste accessible ; un document seulement sonore est accepté | `tests/adversarial/test_structured.py::test_duplicate_view_order_gives_no_page_number`, `tests/adversarial/test_structured.py::test_gap_in_view_sequence_gives_no_page_number`, `tests/adversarial/test_structured.py::test_sound_only_document_is_accepted` |
| Chaque analyseur rend un modèle valide ou sa propre erreur typée, quelle que soit la réponse (Hypothesis) | `tests/test_properties.py` |

## Identité

| Garantie | Preuve |
|---|---|
| Une notice sans ARK ne reçoit pas l'ARK demandé | `tests/adversarial/test_identity.py::test_record_without_ark_is_not_attributed_the_requested_ark` |
| Pagination, `info.json`, manifeste et fascicules d'une autre ressource sont refusés | `tests/adversarial/test_identity.py::test_pagination_of_another_document_is_rejected`, `tests/adversarial/test_identity.py::test_info_json_of_another_view_is_rejected`, `tests/adversarial/test_identity.py::test_manifest_of_another_document_is_rejected`, `tests/adversarial/test_identity.py::test_issues_of_another_periodical_are_rejected`, `tests/adversarial/test_identity.py::test_issues_of_another_year_are_rejected` |
| Les vraies réponses sont acceptées et vérifiées | `tests/adversarial/test_identity.py::test_control_real_record_pagination_info_manifest_issues_are_accepted` |
| Une preuve (`Evidence`) n'est vérifiée que si toutes ses réponses le sont | `tests/test_geometry.py::test_evidence_from_real_responses`, `tests/test_geometry.py::test_unverifiable_info_makes_evidence_unverifiable` |

## Recherche

| Garantie | Preuve |
|---|---|
| Une notice SRU défectueuse est rendue sans ARK et signalée ; les autres notices de la page restent lisibles | `tests/test_sru_records.py::test_uri_and_identifier_must_agree`, `tests/test_sru_records.py::test_a_walk_goes_on_past_a_bad_record_and_says_so` |
| Un parcours SRU dit s'il est complet ; une répétition de pages est détectée | `tests/test_sru_records.py::test_complete_walk_and_report`, `tests/adversarial/test_search.py::test_non_adjacent_repetition_is_detected` |
| Un total qui change pendant le parcours est signalé comme une dérive | `tests/test_sru_records.py::test_total_changed_at_the_end_is_drift`, `tests/test_correctness_regressions.py::test_search_all_rejects_a_total_that_changes` |

## Transport et quotas

| Garantie | Preuve |
|---|---|
| L'espacement par défaut ne dépasse un quota publié sur aucune minute glissante, et en emploie 90 % dans la durée ; la table est datée et sourcée | `tests/test_quotas.py::test_no_minute_exceeds_a_published_quota`, `tests/test_quotas.py::test_default_pacing_never_exceeds_ninety_percent_of_a_published_quota`, `tests/test_quotas.py::test_the_table_is_what_the_public_page_says` |
| Le budget d'octets des images compte en mégaoctets décimaux sur une fenêtre glissante ; les transferts en cours y sont comptés d'avance | `tests/test_quotas.py::test_image_byte_budget_uses_decimal_megabytes`, `tests/test_limiter_backends.py::test_byte_budget_waits_for_the_window`, `tests/test_limiter_backends.py::test_transfers_under_way_count_against_the_byte_budget`, `tests/test_limiter_backends.py::test_one_reader_of_large_images_stays_under_the_published_budget` |
| Les commandes `gallica` d'un utilisateur partagent leur espacement | `tests/test_cli.py::test_commands_share_their_pacing` |
| Aucune requête ne part pendant une pause, même déjà en attente ; `Retry-After` s'applique en entier ; une pause plus courte n'abrège pas la pause en cours | `tests/adversarial/test_transport.py::test_a_request_already_waiting_does_not_leave_during_the_pause`, `tests/adversarial/test_transport.py::test_the_whole_retry_after_is_applied_to_the_shared_pause`, `tests/test_transport.py::test_a_shorter_pause_does_not_shorten_the_current_one` |
| Les mêmes propriétés tiennent pour les trois états partagés (mémoire, SQLite, Redis) | `tests/test_limiter_backends.py::test_slots_respect_intervals_pauses_and_byte_budget`, `tests/test_limiter_backends.py::test_a_pause_invalidates_waiting_reservations` |
| Des processus réels partagent l'espacement | `tests/test_limiter_backends.py::test_processes_share_the_limit` |
| Les erreurs sont typées ; seules les erreurs passagères sont réessayées | `tests/test_transport.py::test_non_retryable_statuses_raise_typed_errors_immediately`, `tests/test_transport.py::test_server_errors_are_retryable_only_when_transient` |
| Jamais de relance immédiate, même avec `Retry-After: 0` ; un certificat refusé n'est pas réessayé | `tests/test_transport.py::test_the_gateway_is_never_asked_again_at_once`, `tests/test_transport.py::test_a_refused_certificate_is_not_retried` |
| Le transfert long d'un processus n'efface pas celui d'un autre | `tests/test_limiter_backends.py::test_a_long_transfer_does_not_erase_the_one_of_another_process` |
| Les chemins de la passerelle sont écrits en un seul endroit | `tests/test_routes.py::test_gateway_layout_is_written_once` |

## Corpus

| Garantie | Preuve |
|---|---|
| L'URL stockée est celle qui a répondu | `tests/test_corpus.py::test_recorded_source_urls_are_the_urls_actually_requested` |
| La reprise réutilise les fichiers vérifiés sans requête, et redemande les fichiers manquants ou altérés | `tests/test_corpus.py::test_resume_reuses_verified_files_without_requests`, `tests/test_corpus.py::test_resume_refetches_missing_and_corrupted_files` |
| Une autre passerelle n'est pas confondue avec la première | `tests/adversarial/test_corpus.py::test_resume_from_another_gateway_fetches_again` |
| Chaque réponse est conservée octet pour octet, à côté de ce que le SDK en tire quand il la transforme | `tests/test_corpus_format.py::test_every_response_is_kept_as_received` |
| Un document n'est dit sans OCR que si la pagination, la notice, l'ALTO et le texte de vues réparties sont d'accord ; un seul désaccord, un accès refusé ou une panne suffit à ne pas conclure | `tests/test_corpus_format.py::test_a_document_without_ocr_is_complete_once_every_service_agrees`, `tests/test_corpus_format.py::test_ocr_that_the_pagination_denies_is_fetched`, `tests/test_corpus_format.py::test_one_service_that_disagrees_is_enough_to_ask_for_the_ocr`, `tests/test_corpus_format.py::test_a_refused_access_is_not_an_absence`, `tests/test_corpus_format.py::test_an_absence_concluded_from_one_view_is_asked_again`, `tests/test_received.py::test_a_text_that_exists_or_fails_denies_the_absence_of_ocr`, `tests/test_corpus_format.py::test_a_server_error_on_a_document_with_ocr_is_a_retryable_failure` |
| Un sac exporté dit ce qui lui manque ; son état est celui du corpus d'origine | `tests/test_export.py::test_the_bag_says_what_is_not_in_it`, `tests/test_export.py::test_absences_are_exported` |
| Les droits du manifeste IIIF sont repris tels quels, distincts de `dc:rights` | `tests/test_export.py::test_rights_of_the_manifest`, `tests/test_export.py::test_rights_and_source_of_each_document` |
| Un corpus tiré d'une recherche garde la requête, son rapport et les notices laissées de côté | `tests/test_corpus_format.py::test_a_corpus_remembers_the_search_it_comes_from`, `tests/test_corpus_format.py::test_records_without_a_document_on_gallica_are_listed` |
| Après un arrêt à n'importe quelle écriture (500 tirages), la reprise rend le même corpus ; de même après la mort d'un vrai processus | `tests/test_corpus_interruptions.py::test_resume_after_any_crash`, `tests/test_corpus_interruptions.py::test_crash_points_cover_every_primitive_call`, `tests/test_corpus_interruptions.py::test_a_killed_process_leaves_a_corpus_that_resumes` |
| Une dernière ligne de journal déchirée est isolée ; un enregistrement qui ne correspond pas à la requête n'est pas cru | `tests/test_corpus.py::test_torn_last_journal_line_is_ignored_and_isolated`, `tests/test_corpus.py::test_a_journal_record_that_does_not_match_the_request_is_not_trusted` |
| Un million d'artefacts : reprise sans réseau en moins de 500 Mo et de 400 s de processeur (la durée, de 3 à 15 min, est surtout celle du disque) | workflow `scale` (`scripts/bench_corpus_scale.py`) |
| L'état et les exports ne gardent pas le corpus en mémoire ; l'état en flux est celui du rapport | `tests/test_corpus_index.py::test_reading_a_corpus_does_not_keep_it_in_memory`, `tests/test_corpus_runs.py::test_the_walk_gives_the_status_document_by_document`, workflow `scale` |
| Chaque ligne d'une exécution porte son `run_id` ; le plan est identifié par son empreinte canonique ; une exécution interrompue n'a pas de fin | `tests/test_corpus_runs.py::test_a_run_records_its_plan_and_its_end`, `tests/test_corpus_runs.py::test_an_interrupted_run_has_no_end`, `tests/test_corpus_runs.py::test_plan_id_is_canonical` |
| Un fichier intègre que les validateurs actuels refusent est téléchargé à nouveau | `tests/test_corpus_freshness.py::test_a_stored_file_the_validators_now_refuse_is_fetched_again`, `tests/test_corpus_freshness.py::test_revalidate_content_per_kind` |
| `max_age` et `revalidate="if-changed"` : un document dont la notice a changé est téléchargé à nouveau en entier ; le statut `temporal` dit si les notices lues portent la même date, sans rien affirmer de l'OCR ni des images | `tests/test_corpus_freshness.py::test_max_age`, `tests/test_corpus_freshness.py::test_if_changed_reads_the_notice_and_fetches_a_changed_document_again`, `tests/test_corpus_freshness.py::test_temporal_status_across_runs` |
| L'état du corpus, calculé sans réseau, distingue fichiers stockés, échecs, fichiers altérés et artefacts jamais obtenus | `tests/test_corpus_runs.py::test_status_compares_the_last_plan_with_the_directory` |
| Chaque export reprend les droits et la source de chaque document tels que les donne sa notice ; la table CSV n'est écrite que si chaque fichier correspond au journal | `tests/test_export.py::test_rights_and_source_of_each_document`, `tests/test_export.py::test_export_csv_alone` |
| Les exports BagIt et RO-Crate sont valides pour les outils tiers | `tests/test_export.py::test_bagit_validates`, `tests/test_export.py::test_ro_crate_validates` |
| Un fichier refusé depuis n'est pas exporté ; un export n'efface pas celui d'à côté | `tests/test_export.py::test_a_file_refused_since_is_not_exported`, `tests/test_export.py::test_an_export_under_way_is_not_deleted` |
| Les chemins du manifeste sont relatifs au corpus, quel que soit le répertoire donné | `tests/test_corpus.py::test_manifest_paths_are_relative_to_the_corpus` |

## Modèle, API et outils

| Garantie | Preuve |
|---|---|
| Une notice Dublin Core ne change pas avec sa source | `tests/adversarial/test_model.py::test_dublin_core_record_does_not_change_with_its_source` |
| Un fascicule dont le libellé et le service donnent deux jours n'a pas de date, et le dit | `tests/test_periodical.py::test_a_day_that_contradicts_the_label_is_not_given` |
| Un ALTO refusé reste lisible tel que reçu | `tests/adversarial/test_alto.py::test_a_refused_alto_can_still_be_read` |
| Une référence de vue fait l'aller-retour | `tests/adversarial/test_model.py::test_view_reference_round_trips` |
| Les champs publics sont ceux du schéma audité | `tests/test_public_api.py::test_typed_result_fields_are_the_audited_release_schema` |
| Chaque commande de la CLI nomme une capacité ; les recettes n'emploient que des capacités connues | `tests/test_cli.py::test_every_command_names_a_capability`, `tests/test_agent_contracts.py::test_recipes_only_reference_known_capabilities` |
| Un agent MCP peut exécuter chaque commande à partir des seuls descripteurs publiés ; un échec reste un résultat d'outil | `tests/test_mcp_server.py::test_calls_return_the_cli_envelope`, `tests/test_mcp_server.py::test_failures_are_tool_errors_not_protocol_errors`, `tests/test_mcp_server.py::test_stdio_end_to_end` |
| La CLI et le serveur MCP écrivent leur JSON en UTF-8, quel que soit l'encodage du système | `tests/test_cli.py::test_the_output_is_utf8_whatever_the_system` |
| Un corpus incomplet a son code de sortie ; une interruption garde l'enveloppe JSON ; une commande n'écrase aucun fichier | `tests/test_cli.py::test_an_incomplete_corpus_has_its_exit_code`, `tests/test_cli.py::test_an_interruption_is_an_envelope_too`, `tests/test_cli.py::test_alto_and_image_commands` |
| Chaque capacité a une commande ou une raison écrite de ne pas en avoir | `tests/test_cli_schema.py::test_every_capability_has_a_command_or_a_reason` |
| La sortie réelle de chaque commande, réussite ou erreur, est conforme au schéma JSON publié, qui est à jour | `tests/test_cli_schema.py::test_outputs_validate`, `tests/test_cli_schema.py::test_corpus_commands_validate`, `tests/test_cli_schema.py::test_errors_validate`, `tests/test_cli_schema.py::test_generated_files_are_committed` |
| Les couches respectent leurs contrats d'import | `lint-imports` (contrats de `pyproject.toml`), en CI |

## Ce que mesure le réseau public

Les comportements de la passerelle qui ne se testent pas hors ligne sont mesurés depuis GitHub Actions : workflow `mesures` (plafonds d'images, en-têtes, SRU ; voir [quotas.md](quotas.md)) et banc documentaire `banc` (issues et identité d'une soixantaine de documents ; voir `bench/README.md`). Ce sont des observations datées, pas des garanties.
