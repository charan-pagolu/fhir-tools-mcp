# CLAUDE.md — Project Context

## What this is

An MCP (Model Context Protocol) server exposing FHIR resource validation, synthetic test-fixture generation, and HIPAA-safe logging review as callable tools. Grounded in real FHIR/healthcare API integration experience — built as a general-purpose dev tool for anyone working with FHIR resources.

## Stack

* Python 3.12, MCP SDK (`mcp[cli]==1.9.4`, FastMCP)
* Pydantic v2 for tool input validation
* pytest / pytest-asyncio for testing
* No external FHIR validation library dependency — checks are hand-implemented against core FHIR structural rules, by design, to keep the server dependency-light

## Files

```
server.py       - 3 MCP tools + their pure analysis/generation functions
test_server.py  - 13 tests covering validation, fixture gen, logging review
README.md       - usage, rationale, example output
requirements.txt
```

## Key design decisions (don't break these)

1. `SYNTHETIC_TEMPLATES` in `server.py` generates ONLY obviously fake data (`TEST-` prefixed ids, placeholder names/dates). Never add a template that could be mistaken for real patient data, and never wire this tool to any real patient data source.
2. `KNOWN_CODING_SYSTEMS` is an intentional allowlist (LOINC, SNOMED CT, ICD-10, RxNorm, etc.) — resources using systems outside this list are flagged as "unrecognized", which will include some legitimate but less-common systems. This is a known limitation, documented in the README, not a bug to silently "fix" by removing the check.
3. The HIPAA-safe-logging check (`_check_logging_safety`) uses a negative lookahead `(?!\.\w)` to distinguish "logging the whole resource object" (unsafe) from "logging just resource.id" (safe). If extending this check, preserve that distinction — it's the main source of test coverage in this area.

## Commands

```bash
pip install -r requirements.txt
python server.py       # run the MCP server (stdio transport)
pytest -v               # run tests
```

## Status

* [x] 3 tools implemented and tested (validate, generate fixture, check logging)
* [x] 13 passing tests
* [x] README with rationale + example
* [ ] Not yet pushed to GitHub — see repo setup instructions below

## Possible next steps

* [ ] Expand `REQUIRED_FIELDS` to cover more FHIR resource types
* [ ] Add a tool that validates against a specific FHIR Implementation Guide / profile, not just base resource structure
* [ ] Add a redaction tool that scrubs PHI fields from a resource for safe logging, rather than only flagging unsafe patterns

## Notes for whoever (Claude) picks this up next

* Never add real patient data anywhere in this repo, including in tests, examples, or comments — synthetic/obviously-fake data only, always.
* This project intentionally does not reference any specific employer, job description, or company — keep it a general-purpose portfolio tool.
