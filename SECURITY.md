# Security policy

## Supported versions

Security fixes are released for the latest 1.x version.

## Reporting a vulnerability

Please report vulnerabilities privately through [GitHub private vulnerability reporting](https://github.com/maribakulj/gallica-sdk/security/advisories/new), not in a public issue. Include the affected version, a minimal reproduction and the impact you see.

You should receive an acknowledgement within a week. Once a fix is released, the advisory is published with credit to the reporter unless they prefer otherwise.

## Scope

In scope: the `gallica-sdk` package and its `gallica` command, for example path traversal or overwrite outside the output directory in `Corpus.fetch`, unsafe parsing of service responses, or credentials leaking into requests.

Out of scope: the BnF services themselves (gallica.bnf.fr, openapi.bnf.fr). Report problems with those services to the BnF.

## Design notes

- The SDK sends no credentials and stores none; it only talks to the configured gateway URL over HTTPS by default.
- XML responses are parsed with the standard library without external entity resolution; response bodies are capped (`max_response_bytes`, 64 MiB by default).
- Corpus files are written under the chosen output directory only, with paths derived from validated ARKs and view numbers.
