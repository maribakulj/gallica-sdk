"""Does the test cited for a guarantee fail when the guarantee is broken?

Each fault below breaks one sentence of ``docs/garanties.md`` in a copy of the SDK, then
runs the tests cited as its proof: one of them must fail. A test that passes with the
fault proves nothing.

    python scripts/planted_faults.py            # every fault (the CI job "guarantees")
    python scripts/planted_faults.py corpus     # those whose file or test contains "corpus"

``tests/test_guarantees.py`` checks that every test the page cites has a fault here, and
every row without a test a reason not to have one (:data:`WITHOUT_FAULT`).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "src" / "gallica"


@dataclass(frozen=True)
class Fault:
    #: Test cited in the page, without the ``tests/`` prefix.
    test: str
    #: File of the package, and the text to replace, present exactly once.
    file: str
    old: str
    new: str


FAULTS = (
    # --- responses
    Fault(
        "adversarial/test_images.py::test_truncated_jpeg_is_rejected",
        "client.py",
        "if not header.complete:",
        "if False:",
    ),
    Fault(
        "adversarial/test_images.py::test_text_served_as_jpeg_is_rejected",
        "formats/image.py",
        'raise ImageFormatError("not a JPEG, PNG, WebP or GIF image")',
        'return ImageHeader("jpeg", 1000, 1000, True)',
    ),
    Fault(
        "adversarial/test_images.py::test_png_received_for_a_jpg_request_is_rejected",
        "client.py",
        "if expected_format is not None and header.format != expected_format:",
        "if False:",
    ),
    Fault(
        "adversarial/test_images.py::test_image_of_another_width_is_rejected",
        "client.py",
        "if obtained > requested or abs(longest - IIIF_MAX_SIDE) > 1:",
        "if obtained > requested:",
    ),
    Fault(
        "adversarial/test_alto.py::test_unknown_namespace_is_rejected",
        "formats/alto.py",
        "if namespace not in ALTO_NAMESPACES:",
        "if False:",
    ),
    Fault(
        "adversarial/test_alto.py::test_word_outside_the_page_is_rejected",
        "formats/alto.py",
        'if x + (values["WIDTH"] or 0.0) > max_x or y + (values["HEIGHT"] or 0.0) > max_y:',
        "if False:",
    ),
    Fault(
        "adversarial/test_alto.py::test_alto_of_another_view_is_rejected",
        "identity.py",
        'found.append((f"fileName={file_name}", int(match[1]) == view, IdentityScope.PART))',
        'found.append((f"fileName={file_name}", True, IdentityScope.PART))',
    ),
    Fault(
        "adversarial/test_alto.py::test_alto_of_another_document_is_rejected",
        "identity.py",
        'found.append((f"@ID={alto_id}", same, IdentityScope.DOCUMENT_NUMBER))',
        'found.append((f"@ID={alto_id}", True, IdentityScope.DOCUMENT_NUMBER))',
    ),
    Fault(
        "adversarial/test_text.py::test_json_error_is_rejected",
        "formats/text.py",
        "if _is_json(stripped):",
        "if False:",
    ),
    Fault(
        "adversarial/test_text.py::test_xml_error_is_rejected",
        "formats/text.py",
        "if _is_xml_document(stripped):",
        "if False:",
    ),
    Fault(
        "adversarial/test_text.py::test_undeclared_latin1_is_decoded_without_replacement",
        "formats/text.py",
        "return DecodedText(content.decode(encoding), encoding, False)",
        'return DecodedText(content.decode(encoding, "replace"), encoding, False)',
    ),
    Fault(
        "adversarial/test_structured.py::test_negative_coordinates_are_rejected",
        "client.py",
        "if min(match.hpos, match.vpos, match.width, match.height) < 0:",
        "if False:",
    ),
    Fault(
        "adversarial/test_structured.py::test_box_outside_the_page_is_rejected",
        "client.py",
        "if item.page_width is not None and match.hpos + match.width > item.page_width:",
        "if False:",
    ),
    Fault(
        "adversarial/test_structured.py::test_hit_on_another_view_is_rejected",
        "identity.py",
        'found.append((f"p_id={page_id}", int(match[1]) == view, IdentityScope.PART))',
        'found.append((f"p_id={page_id}", True, IdentityScope.PART))',
    ),
    Fault(
        "adversarial/test_structured.py::test_duplicate_view_order_gives_no_page_number",
        "parsing.py",
        "pages=() if anomalies else tuple(pages),",
        "pages=tuple(pages),",
    ),
    Fault(
        "adversarial/test_structured.py::test_sound_only_document_is_accepted",
        "parsing.py",
        "if image_views == 0 and not audio_views:",
        "if image_views == 0:",
    ),
    Fault(
        "test_properties.py",
        "parsing.py",
        "except (ET.ParseError, LookupError, ValueError) as exc:\n"
        '        raise GallicaResponseError(f"invalid XML response for {expected_root}") from exc',
        "except LookupError as exc:\n"
        '        raise GallicaResponseError(f"invalid XML response for {expected_root}") from exc',
    ),
    Fault(
        "test_alto_format.py::test_both_alto_routes_give_the_same_words",
        "parsing.py",
        'return match.group(1) + b"UTF-8" + match.group(3) + content[match.end() :]',
        "return content",
    ),
    Fault(
        "test_gateway_fixtures.py::test_alto_declared_encoding_is_corrected",
        "client.py",
        "return read_alto(fix_declared_encoding(response.content))",
        "return read_alto(response.content)",
    ),
    # --- identity
    Fault(
        "adversarial/test_identity.py::test_record_without_ark_is_not_attributed_the_requested_ark",
        "identity.py",
        "    if not scopes:\n        return IdentityEvidence(IdentityStatus.UNVERIFIABLE)\n",
        "    if not scopes:\n        return IdentityEvidence(IdentityStatus.VERIFIED)\n",
    ),
    Fault(
        "adversarial/test_identity.py::test_pagination_of_another_document_is_rejected",
        "client.py",
        "if evidence.status is IdentityStatus.CONTRADICTED:\n            raise",
        "if False:\n            raise",
    ),
    Fault(
        "adversarial/test_identity.py::test_info_json_of_another_view_is_rejected",
        "identity.py",
        "same = match[1] == ark and int(match[2]) == view",
        "same = match[1] == ark",
    ),
    Fault(
        "adversarial/test_identity.py::test_control_real_record_pagination_info_manifest_issues_are_accepted",
        "identity.py",
        "status = IdentityStatus.VERIFIED if needed <= set(scopes) else IdentityStatus.PARTIAL",
        "status = IdentityStatus.PARTIAL",
    ),
    Fault(
        "test_geometry.py::test_unverifiable_info_makes_evidence_unverifiable",
        "client.py",
        "for evidence in (results.identity, info.identity)",
        "for evidence in (results.identity,)",
    ),
    # --- search
    Fault(
        "test_sru_records.py::test_uri_and_identifier_must_agree",
        "parsing.py",
        "if ark is not None and own and ark not in own:",
        "if False:",
    ),
    Fault(
        "test_sru_records.py::test_a_walk_goes_on_past_a_bad_record_and_says_so",
        "search.py",
        "anomalies=(*self._problems, *anomalies),",
        "anomalies=anomalies,",
    ),
    Fault(
        "adversarial/test_search.py::test_non_adjacent_repetition_is_detected",
        "search.py",
        "self._seen |= keys",
        "self._seen = keys",
    ),
    Fault(
        "test_sru_records.py::test_complete_walk_and_report",
        "search.py",
        "self._finish(SearchStatus.COMPLETE, total, ())",
        "self._finish(SearchStatus.LIMITED, total, ())",
    ),
    Fault(
        "test_sru_records.py::test_total_changed_at_the_end_is_drift",
        "search.py",
        "if total == announced:",
        "if True:",
    ),
    # --- transport and quotas
    Fault(
        "test_quotas.py::test_no_minute_exceeds_a_published_quota",
        "quotas.py",
        "bucket: 60.0 / (limit * share)",
        "bucket: 50.0 / (limit * share)",
    ),
    Fault(
        "test_quotas.py::test_no_minute_exceeds_a_published_quota",
        "limiting.py",
        "                    self._next_free[key] = slot + interval\n",
        "                    self._next_free[key] = now + interval\n",
    ),
    Fault(
        "test_limiter_backends.py::test_transfers_under_way_count_against_the_byte_budget",
        "limiting.py",
        "self._transfers[transfer] = (slot, expected)",
        "self._transfers[transfer] = (slot, 0)",
    ),
    Fault(
        "test_limiter_backends.py::test_one_reader_of_large_images_stays_under_the_published_budget",
        "transport.py",
        "return self.backend.reserve(keys, self.intervals, budget, expected)",
        "return self.backend.reserve(keys, self.intervals, budget, 1)",
    ),
    Fault(
        "test_cli.py::test_commands_share_their_pacing",
        "cli.py",
        "limiter = None if backend is None else RateLimiter(backend=backend)",
        "limiter = RateLimiter()",
    ),
    Fault(
        "adversarial/test_transport.py::test_a_request_already_waiting_does_not_leave_during_the_pause",
        "transport.py",
        "if self.backend.admitted(reservation.epoch):",
        "if True:",
    ),
    Fault(
        "test_transport.py::test_a_shorter_pause_does_not_shorten_the_current_one",
        "limiting.py",
        "            if until > self._pause_until:",
        "            if True:",
    ),
    Fault(
        "test_limiter_backends.py::test_slots_respect_intervals_pauses_and_byte_budget",
        "limiting.py",
        '"UPDATE pause SET until = ?, epoch = ? WHERE id = 0", (new_until, epoch + 1)',
        '"UPDATE pause SET until = ?, epoch = ? WHERE id = 0", (until, epoch + 1)',
    ),
    Fault(
        "test_limiter_backends.py::test_processes_share_the_limit",
        "limiting.py",
        "            self.path, timeout=timeout, isolation_level=None, check_same_thread=False",
        '            ":memory:", timeout=timeout, isolation_level=None, check_same_thread=False',
    ),
    Fault(
        "test_transport.py::test_non_retryable_statuses_raise_typed_errors_immediately",
        "transport.py",
        "elif status == 410:\n        error_class = GallicaGoneError",
        "elif status == 410:\n        error_class = GallicaHTTPError",
    ),
    Fault(
        "test_routes.py::test_gateway_layout_is_written_once",
        "quotas.py",
        "DEFAULT_SHARE = 0.9",
        'DEFAULT_SHARE = 0.9\nSRU = "/recherche/sru/gallica/1.0.0/sru"',
    ),
    # --- corpus
    Fault(
        "test_corpus.py::test_recorded_source_urls_are_the_urls_actually_requested",
        "corpus.py",
        "source_url=source.url,",
        'source_url=source.url.split("?")[0],',
    ),
    Fault(
        "test_corpus.py::test_resume_refetches_missing_and_corrupted_files",
        "corpus.py",
        "same = len(content) == size and hashlib.sha256(content).hexdigest() == sha256",
        "same = len(content) == size",
    ),
    Fault(
        "adversarial/test_corpus.py::test_resume_from_another_gateway_fetches_again",
        "corpus.py",
        '            "gateway": gateway,\n',
        "",
    ),
    Fault(
        "test_corpus_format.py::test_every_response_is_kept_as_received",
        "corpus.py",
        "_write_atomic(root / record.received_path, source.content)",
        "_write_atomic(root / record.received_path, content)",
    ),
    Fault(
        "test_corpus_format.py::test_a_document_without_ocr_is_complete_once_every_service_agrees",
        "corpus.py",
        "if pages.has_content is False and document_views and wanted:",
        "if False:",
    ),
    Fault(
        "test_corpus_format.py::test_ocr_that_the_pagination_denies_is_fetched",
        "corpus.py",
        'if kind == "alto" or found[0]:',
        "if False:",
    ),
    Fault(
        "test_corpus_format.py::test_one_service_that_disagrees_is_enough_to_ask_for_the_ocr",
        "corpus.py",
        'for kind in ("alto", "text"):\n                for view in asked:',
        'for kind in ("alto",):\n                for view in asked:',
    ),
    Fault(
        "test_corpus_format.py::test_a_refused_access_is_not_an_absence",
        "corpus.py",
        "                    except GallicaError:\n                        return None\n                    if kind",
        "                    except GallicaError:\n                        continue\n                    if kind",
    ),
    Fault(
        "test_corpus_format.py::test_an_absence_concluded_from_one_view_is_asked_again",
        "corpus.py",
        "all(raw.get(name) for name in needed)",
        'raw.setdefault("probed_views", [1])',
    ),
    Fault(
        "test_received.py::test_a_text_that_exists_or_fails_denies_the_absence_of_ocr",
        "client.py",
        "has_content is False and not self._text(ark, view=view)",
        "has_content is False",
    ),
    Fault(
        "test_corpus_format.py::test_a_server_error_on_a_document_with_ocr_is_a_retryable_failure",
        "corpus.py",
        'retryable=exc.retryable or (request.kind == "alto" and status == 500),',
        "retryable=exc.retryable,",
    ),
    Fault(
        "test_export.py::test_the_bag_says_what_is_not_in_it",
        "export.py",
        'word = "Complete" if status.complete else "Incomplete"',
        'word = "Complete"',
    ),
    Fault(
        "test_export.py::test_rights_of_the_manifest",
        "export.py",
        "        rights=rights,\n    )",
        "        rights=None,\n    )",
    ),
    Fault(
        "test_corpus_format.py::test_a_corpus_remembers_the_search_it_comes_from",
        "corpus.py",
        '"selection": self.selection,',
        '"selection": None,',
    ),
    Fault(
        "test_corpus_interruptions.py::test_resume_after_any_crash",
        "corpus.py",
        '                line = b"\\n" + line\n',
        "                pass\n",
    ),
    Fault(
        "test_corpus.py::test_torn_last_journal_line_is_ignored_and_isolated",
        "corpus.py",
        '                line = b"\\n" + line\n',
        "                pass\n",
    ),
    Fault(
        "test_corpus_runs.py::test_plan_id_is_canonical",
        "corpus.py",
        'encoded = json.dumps(plan, ensure_ascii=False, sort_keys=True, separators=(",", ":"))',
        'encoded = json.dumps(plan, ensure_ascii=False, separators=(",", ":"))',
    ),
    Fault(
        "test_corpus_runs.py::test_an_interrupted_run_has_no_end",
        "corpus.py",
        "tuple((run, run in finished) for run in runs)",
        "tuple((run, True) for run in runs)",
    ),
    Fault(
        "test_corpus_freshness.py::test_a_stored_file_the_validators_now_refuse_is_fetched_again",
        "corpus.py",
        "return f\"it names another document or view ({', '.join(evidence.signals)})\"",
        "return None",
    ),
    Fault(
        "test_corpus_freshness.py::test_max_age",
        "corpus.py",
        "if oldest is not None and _parse_time(record.retrieved_at) < oldest:",
        "if False:",
    ),
    Fault(
        "test_corpus_freshness.py::test_if_changed_reads_the_notice_and_fetches_a_changed_document_again",
        "corpus.py",
        "unchanged = record is not None and version is not None and previous == version",
        "unchanged = record is not None",
    ),
    Fault(
        "test_corpus_runs.py::test_status_compares_the_last_plan_with_the_directory",
        "corpus.py",
        'outcome if whole else "damaged",',
        "outcome,",
    ),
    Fault(
        "test_export.py::test_export_csv_alone",
        "export.py",
        "if length != size or found != sha256:",
        "if False:",
    ),
    Fault(
        "test_export.py::test_rights_and_source_of_each_document",
        "export.py",
        'dc_rights=tagged("rights"),',
        "dc_rights=(),",
    ),
    Fault(
        "test_export.py::test_bagit_validates",
        "export.py",
        "{sums[name]}  data/{path}",
        "{sums[name][:-1]}0  data/{path}",
    ),
    # --- model, API and tools
    Fault(
        "adversarial/test_model.py::test_dublin_core_record_does_not_change_with_its_source",
        "models.py",
        'object.__setattr__(self, "fields", MappingProxyType(frozen))',
        'object.__setattr__(self, "fields", self.fields)',
    ),
    Fault(
        "adversarial/test_model.py::test_view_reference_round_trips",
        "ids.py",
        "parts.append(self.suffix)",
        "pass",
    ),
    Fault(
        "test_public_api.py::test_typed_result_fields_are_the_audited_release_schema",
        "models.py",
        "    anomalies: tuple[str, ...] = ()\n",
        "    anomalies: tuple[str, ...] = ()\n    novelty: str = ''\n",
    ),
    Fault(
        "test_cli.py::test_every_command_names_a_capability",
        "cli.py",
        '"toc": "document_toc",',
        '"toc": "document_table",',
    ),
    Fault(
        "test_cli_schema.py::test_every_capability_has_a_command_or_a_reason",
        "cli.py",
        '    "document": "a handle: every document command takes the ARK",\n',
        "",
    ),
    Fault(
        "test_cli_schema.py::test_outputs_validate",
        "cli.py",
        '                "retrieved_at": retrieved_at,\n',
        '                "retrieved_on": retrieved_at,\n',
    ),
    Fault(
        "test_cli_schema.py::test_errors_validate",
        "cli.py",
        "    _dump(_error_payload(exc), pretty=pretty)\n",
        '    _dump({"ok": False}, pretty=pretty)\n',
    ),
    Fault(
        "test_mcp_server.py::test_calls_return_the_cli_envelope",
        "cli.py",
        '            "ok": True,\n',
        '            "done": True,\n',
    ),
    # --- third review
    Fault(
        "test_transport.py::test_the_gateway_is_never_asked_again_at_once",
        "transport.py",
        "if delay < 1 else delay",
        "if False else delay",
    ),
    Fault(
        "test_transport.py::test_a_refused_certificate_is_not_retried",
        "transport.py",
        "if attempt >= self._retries or not exc.retryable:",
        "if attempt >= self._retries:",
    ),
    Fault(
        "test_limiter_backends.py::test_a_long_transfer_does_not_erase_the_one_of_another_process",
        "limiting.py",
        "name = secrets.randbits(62)",
        'name = db.execute("SELECT COUNT(*) + 1 FROM transfers").fetchone()[0]',
    ),
    Fault(
        "test_export.py::test_a_file_refused_since_is_not_exported",
        "corpus.py",
        '"DELETE FROM stored WHERE ark = ? AND path = ?", (ark, str(line.get("path")))',
        '"DELETE FROM stored WHERE ark = ? AND path = ?", (ark, "")',
    ),
    Fault(
        "test_export.py::test_an_export_under_way_is_not_deleted",
        "export.py",
        "if partial.exists():\n        raise ExportError(",
        "if partial.exists():\n        shutil.rmtree(partial)\n    if False:\n        raise ExportError(",
    ),
    Fault(
        "test_corpus.py::test_manifest_paths_are_relative_to_the_corpus",
        "corpus.py",
        'prefix = len(str(root / "x")) - 1',
        "prefix = len(str(root)) + 1",
    ),
    Fault(
        "test_periodical.py::test_a_day_that_contradicts_the_label_is_not_given",
        "client.py",
        "when.year != year or said not in (None, when)",
        "when.year != year",
    ),
    Fault(
        "adversarial/test_alto.py::test_a_refused_alto_can_still_be_read",
        "client.py",
        "            exc.content = response.content\n",
        "",
    ),
    Fault(
        "test_cli.py::test_an_incomplete_corpus_has_its_exit_code",
        "cli.py",
        "                    code = EXIT_INCOMPLETE\n",
        "                    code = EXIT_OK\n",
    ),
    Fault(
        "test_cli.py::test_an_interruption_is_an_envelope_too",
        "cli.py",
        "    except KeyboardInterrupt:",
        "    except StopIteration:",
    ),
    Fault(
        "test_cli.py::test_alto_and_image_commands",
        "cli.py",
        "    if path.exists():\n        raise FileExistsError",
        "    if path.exists():\n        path.unlink()\n    if False:\n        raise FileExistsError",
    ),
    Fault(
        "test_corpus_index.py::test_reading_a_corpus_does_not_keep_it_in_memory",
        "export.py",
        "            for document in _documents(root, journal):\n                for record in document.stored:\n                    for name",
        "            for document in list(_documents(root, journal)):\n                for record in document.stored:\n                    for name",
    ),
    Fault(
        "test_corpus_runs.py::test_the_walk_gives_the_status_document_by_document",
        "corpus.py",
        "self.complete = self.complete and document.complete",
        "self.complete = document.complete",
    ),
    # --- every other test the page cites
    Fault(
        "adversarial/test_images.py::test_jpeg_signature_followed_by_text_is_rejected",
        "formats/image.py",
        'raise ImageFormatError("JPEG without frame header")',
        "size = (200, 200)",
    ),
    Fault(
        "adversarial/test_images.py::test_json_error_served_as_png_is_rejected",
        "formats/image.py",
        '        raise ImageFormatError("not a JPEG, PNG, WebP or GIF image")\n'
        "    if header",
        '        header = ImageHeader("jpeg", 200, 200, True)\n'
        "    if header",
    ),
    Fault(
        "adversarial/test_text.py::test_html_content_type_is_rejected",
        "formats/text.py",
        "    kind, charset = media_type(content_type or \"\")  # pragma: no mutate\n",
        "    kind, charset = media_type(\"text/plain\")\n",
    ),
    Fault(
        "adversarial/test_alto.py::test_empty_alto_is_rejected",
        "formats/alto.py",
        "    if namespace not in ALTO_NAMESPACES:\n"
        "        raise AltoFormatError(f\"unknown ALTO namespace {namespace or '<none>'!r}\")\n"
        '    pages = [element for element in root.iter() if _local(element.tag) == "Page"]\n'
        "    if len(pages) != 1:",
        '    pages = [element for element in root.iter() if _local(element.tag) == "Page"]\n'
        "    if False:",
    ),
    Fault(
        "test_gateway_fixtures.py::test_iiif_alto_keeps_genuine_latin1",
        "parsing.py",
        "    except UnicodeDecodeError:\n"
        "        return content\n"
        "    return match.group(1)",
        "    except UnicodeDecodeError:\n"
        "        pass\n"
        "    return match.group(1)",
    ),
    Fault(
        "adversarial/test_structured.py::test_nan_score_is_rejected",
        "client.py",
        "if item.score is not None and not math.isfinite(item.score):",
        "if False:",
    ),
    Fault(
        "adversarial/test_structured.py::test_gap_in_view_sequence_gives_no_page_number",
        "parsing.py",
        "pages=() if anomalies else tuple(pages),",
        "pages=tuple(pages),",
    ),
    Fault(
        "adversarial/test_identity.py::test_manifest_of_another_document_is_rejected",
        "identity.py",
        'found.append((f"id={_NAAN}{value}", value == ark, IdentityScope.DOCUMENT))\n'
        "    others = sorted({value for canvas in canvas_ids for value in _arks_in(canvas)} - {ark})",
        'found.append((f"id={_NAAN}{value}", True, IdentityScope.DOCUMENT))\n'
        "    others: list[str] = []",
    ),
    Fault(
        "adversarial/test_identity.py::test_issues_of_another_periodical_are_rejected",
        "identity.py",
        "periodical == ark, IdentityScope.DOCUMENT",
        "True, IdentityScope.DOCUMENT",
    ),
    Fault(
        "adversarial/test_identity.py::test_issues_of_another_year_are_rejected",
        "identity.py",
        "year_attr.strip() == str(year), IdentityScope.PART",
        "True, IdentityScope.PART",
    ),
    Fault(
        "test_geometry.py::test_evidence_from_real_responses",
        "client.py",
        "box = Region(match.hpos, match.vpos, match.width, match.height, page)",
        "box = Region(match.vpos, match.hpos, match.width, match.height, page)",
    ),
    Fault(
        "test_correctness_regressions.py::test_search_all_rejects_a_total_that_changes",
        "search.py",
        "if page.total != announced:",
        "if False:",
    ),
    Fault(
        "test_quotas.py::test_default_pacing_never_exceeds_ninety_percent_of_a_published_quota",
        "quotas.py",
        "DEFAULT_SHARE = 0.9",
        "DEFAULT_SHARE = 0.95",
    ),
    Fault(
        "test_quotas.py::test_the_table_is_what_the_public_page_says",
        "quotas.py",
        '"text_view": 20',
        '"text_view": 30',
    ),
    Fault(
        "test_quotas.py::test_image_byte_budget_uses_decimal_megabytes",
        "quotas.py",
        "PUBLISHED_IIIF_IMAGE_BYTES_PER_MINUTE = 15_000_000",
        "PUBLISHED_IIIF_IMAGE_BYTES_PER_MINUTE = 15 * 1024 * 1024",
    ),
    Fault(
        "test_limiter_backends.py::test_byte_budget_waits_for_the_window",
        "limiting.py",
        "ready = moment + BYTE_WINDOW_SECONDS",
        "ready = slot",
    ),
    Fault(
        "adversarial/test_transport.py::test_the_whole_retry_after_is_applied_to_the_shared_pause",
        "transport.py",
        "                if response.status_code == 429:\n"
        "                    # The whole pause",
        "                if False:\n"
        "                    # The whole pause",
    ),
    Fault(
        "test_limiter_backends.py::test_a_pause_invalidates_waiting_reservations",
        "limiting.py",
        "return self._epoch == epoch and self._clock() >= self._pause_until",
        "return self._clock() >= self._pause_until",
    ),
    Fault(
        "test_transport.py::test_server_errors_are_retryable_only_when_transient",
        "exceptions.py",
        "return self.status_code in (502, 503, 504)",
        "return self.status_code >= 500",
    ),
    Fault(
        "test_corpus.py::test_resume_reuses_verified_files_without_requests",
        "corpus.py",
        "found = self._reusable(root, request, index) if reuse else None",
        "found = None",
    ),
    Fault(
        "test_export.py::test_absences_are_exported",
        "export.py",
        "        for line in document.absences:\n"
        "            absence = line",
        "        for line in document.absences[:0]:\n"
        "            absence = line",
    ),
    Fault(
        "test_corpus_format.py::test_records_without_a_document_on_gallica_are_listed",
        "corpus.py",
        '"provenance": value.provenance,',
        '"provenance": None,',
    ),
    Fault(
        "test_corpus_interruptions.py::test_crash_points_cover_every_primitive_call",
        "corpus.py",
        "            _write_atomic(request.path, content)\n",
        "            for _ in range(20):\n"
        "                _write_atomic(request.path, content)\n",
    ),
    Fault(
        "test_corpus_interruptions.py::test_a_killed_process_leaves_a_corpus_that_resumes",
        "corpus.py",
        "tuple((run, run in finished) for run in runs)",
        "tuple((run, True) for run in runs)",
    ),
    Fault(
        "test_corpus.py::test_a_journal_record_that_does_not_match_the_request_is_not_trusted",
        "corpus.py",
        "or record.parameters != request.parameters",
        "or False",
    ),
    Fault(
        "test_corpus_runs.py::test_a_run_records_its_plan_and_its_end",
        "corpus.py",
        '"event": "finished",',
        '"event": "ended",',
    ),
    Fault(
        "test_corpus_freshness.py::test_revalidate_content_per_kind",
        "corpus.py",
        "if evidence is not None and evidence.status is IdentityStatus.CONTRADICTED:\n"
        "        return f",
        "if False:\n"
        "        return f",
    ),
    Fault(
        "test_corpus_freshness.py::test_temporal_status_across_runs",
        "corpus.py",
        'return "same-notice" if len(versions) == 1 else "notice-changed"',
        'return "same-notice"',
    ),
    Fault(
        "test_export.py::test_ro_crate_validates",
        "export.py",
        '"license": {"@id": license_url},\n',
        "\n",
    ),
    Fault(
        "test_agent_contracts.py::test_recipes_only_reference_known_capabilities",
        "agent.py",
        '"search", "Gallica.search", ',
        '"search_one_page", "Gallica.search", ',
    ),
    Fault(
        "test_mcp_server.py::test_failures_are_tool_errors_not_protocol_errors",
        "cli.py",
        '        "ok": False,\n'
        '        "error": {',
        '        "ok": True,\n'
        '        "error": {',
    ),
    Fault(
        "test_mcp_server.py::test_stdio_end_to_end",
        "agent.py",
        '"page_alto", "Page.alto"',
        '"page_ocr", "Page.alto"',
    ),
    Fault(
        "test_cli_schema.py::test_corpus_commands_validate",
        "cli.py",
        '"corpus-status": {\n'
        '            "anyOf": [\n'
        "                type_schema(CorpusStatusSummary, defs),",
        '"corpus-status": {\n'
        '            "anyOf": [',
    ),
    Fault(
        "test_cli_schema.py::test_generated_files_are_committed",
        "cli.py",
        'help="Run one SRU search page."',
        'help="Run one search."',
    ),
    Fault(
        "test_cli.py::test_the_output_is_utf8_whatever_the_system",
        "cli.py",
        "if isinstance(sys.stdout, io.TextIOWrapper):",
        "if False:",
    ),
)

#: Rows of the page (by a fragment of their first cell) proved otherwise, and how.
WITHOUT_FAULT = {
    "Un million d'artefacts": "the workflow fails by itself above its two limits",
    "Les couches respectent": "import-linter refuses the import",
}


def _broken_copy(fault: Fault, directory: Path) -> Path:
    source = directory / "src"
    shutil.copytree(PACKAGE, source / "gallica", ignore=shutil.ignore_patterns("__pycache__"))
    target = source / "gallica" / fault.file
    text = target.read_text(encoding="utf-8")
    if text.count(fault.old) != 1:
        raise SystemExit(f"{fault.file}: {text.count(fault.old)} times {fault.old[:80]!r}")
    target.write_text(text.replace(fault.old, fault.new), encoding="utf-8")
    return source


def _run(source: Path, test: str) -> int:
    command = [sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider"]
    environment = {
        **os.environ,
        "PYTHONPATH": str(source),
        "PYTHONDONTWRITEBYTECODE": "1",
        "HYPOTHESIS_STORAGE_DIRECTORY": str(source.parent / "hypothesis"),
    }
    done = subprocess.run(
        [*command, f"tests/{test}"], cwd=ROOT, env=environment, capture_output=True, check=False
    )
    return done.returncode


def main(words: list[str]) -> int:
    chosen = [f for f in FAULTS if not words or any(w in f.file or w in f.test for w in words)]
    problems = 0
    for fault in chosen:
        with tempfile.TemporaryDirectory() as directory:
            code = _run(_broken_copy(fault, Path(directory)), fault.test)
        # 1: a test failed. 0: none did. Anything else: nothing was tested.
        verdict = {0: "NOT SEEN", 1: "seen"}.get(code, f"pytest exit {code}")
        problems += code != 1
        print(f"{verdict:10} {fault.file}: {fault.old.strip().splitlines()[0][:60]} <- {fault.test}")
    print(f"{len(chosen)} faults, {problems} not seen by the test cited")
    return 1 if problems or not chosen else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
