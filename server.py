"""
server.py

FHIR Tools MCP Server -- exposes FHIR resource validation, synthetic
test fixture generation, and HIPAA-safe logging review as MCP tools.

Run: python server.py
"""

import json
import re
import uuid
from datetime import date
from typing import Optional

from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel, Field, ConfigDict

mcp = FastMCP("fhir_tools_mcp")

# ---------------------------------------------------------------------------
# Known-good coding systems, for flagging placeholder/made-up URIs
# ---------------------------------------------------------------------------
KNOWN_CODING_SYSTEMS = {
    "http://loinc.org",
    "http://snomed.info/sct",
    "http://hl7.org/fhir/sid/icd-10",
    "http://hl7.org/fhir/sid/icd-10-cm",
    "http://www.nlm.nih.gov/research/umls/rxnorm",
    "http://unitsofmeasure.org",
    "http://hl7.org/fhir/administrative-gender",
    "http://terminology.hl7.org/CodeSystem/v3-ActCode",
}

# Minimal required-field expectations per resource type. Not exhaustive --
# these are the fields most commonly missing in hand-written test payloads.
REQUIRED_FIELDS = {
    "Patient": [],  # no single required field beyond resourceType per spec,
                     # but we check for identifier/name below as a soft rule
    "Observation": ["status", "code"],
    "Encounter": ["status", "class"],
    "Condition": ["subject"],
    "MedicationRequest": ["status", "intent", "subject"],
    "Practitioner": [],
}

# ---------------------------------------------------------------------------
# Tool: validate a FHIR resource JSON payload
# ---------------------------------------------------------------------------

class ValidateResourceInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    resource_json: str = Field(
        ...,
        description="The FHIR resource as a JSON string to validate",
        min_length=1,
    )


def _validate_fhir_resource(resource_json: str) -> list[dict]:
    """Pure function: runs structural checks on a FHIR resource dict."""
    checks = []

    try:
        resource = json.loads(resource_json)
    except json.JSONDecodeError as e:
        return [{"check": "Valid JSON", "passed": False, "detail": f"JSON parse error: {e}"}]

    # 1. resourceType present and known
    resource_type = resource.get("resourceType")
    if not resource_type:
        checks.append({"check": "resourceType present", "passed": False, "detail": "Missing 'resourceType' field."})
    else:
        checks.append({"check": "resourceType present", "passed": True, "detail": resource_type})

    # 2. id format, if present
    if "id" in resource:
        valid_id = bool(re.match(r"^[A-Za-z0-9\-\.]{1,64}$", str(resource["id"])))
        checks.append({
            "check": "id format valid",
            "passed": valid_id,
            "detail": resource["id"] if valid_id else f"'{resource['id']}' does not match FHIR id format [A-Za-z0-9\\-\\.]{{1,64}}",
        })

    # 3. Required fields per resource type
    if resource_type in REQUIRED_FIELDS:
        for field_name in REQUIRED_FIELDS[resource_type]:
            present = field_name in resource
            checks.append({
                "check": f"required field '{field_name}' present",
                "passed": present,
                "detail": "present" if present else f"missing required field for {resource_type}",
            })

    # Soft check for Patient: should have identifier or name
    if resource_type == "Patient":
        has_id_or_name = "identifier" in resource or "name" in resource
        checks.append({
            "check": "Patient has identifier or name",
            "passed": has_id_or_name,
            "detail": "present" if has_id_or_name else "Patient resource has neither 'identifier' nor 'name'",
        })

    # 4. Reference format checks (recursive scan for {"reference": "..."})
    bad_refs = _find_bad_references(resource)
    checks.append({
        "check": "reference fields well-formed",
        "passed": len(bad_refs) == 0,
        "detail": "all references valid" if not bad_refs else f"malformed references: {bad_refs}",
    })

    # 5. Coding system URIs recognized
    unknown_systems = _find_unknown_coding_systems(resource)
    checks.append({
        "check": "coding systems recognized",
        "passed": len(unknown_systems) == 0,
        "detail": "all recognized" if not unknown_systems else f"unrecognized/placeholder systems: {unknown_systems}",
    })

    return checks


def _find_bad_references(obj, path="") -> list[str]:
    bad = []
    if isinstance(obj, dict):
        if "reference" in obj and isinstance(obj["reference"], str):
            if not re.match(r"^[A-Za-z]+/[A-Za-z0-9-.]{1,64}$", obj["reference"]):
                bad.append(f"{path}.reference = '{obj['reference']}'")
        for k, v in obj.items():
            bad.extend(_find_bad_references(v, f"{path}.{k}"))
    elif isinstance(obj, list):
        for i, item in enumerate(obj):
            bad.extend(_find_bad_references(item, f"{path}[{i}]"))
    return bad


def _find_unknown_coding_systems(obj) -> list[str]:
    unknown = []
    if isinstance(obj, dict):
        if "system" in obj and "code" in obj:  # looks like a Coding element
            system = obj.get("system")
            if system and system not in KNOWN_CODING_SYSTEMS:
                unknown.append(system)
        for v in obj.values():
            unknown.extend(_find_unknown_coding_systems(v))
    elif isinstance(obj, list):
        for item in obj:
            unknown.extend(_find_unknown_coding_systems(item))
    return list(set(unknown))


@mcp.tool(
    name="fhir_validate_resource",
    annotations={
        "title": "Validate FHIR Resource",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
async def validate_resource(params: ValidateResourceInput) -> str:
    """Validate a FHIR resource JSON payload against core structural rules.

    Checks: resourceType present, id format, required fields for known
    resource types (Observation, Encounter, Condition, MedicationRequest),
    reference field format (ResourceType/id), and whether Coding system
    URIs are recognized (LOINC, SNOMED CT, ICD-10, RxNorm, etc.) rather
    than placeholder/made-up values.

    Args:
        params (ValidateResourceInput): resource_json, the FHIR resource
            as a JSON string.

    Returns:
        str: Formatted pass/fail results for each check.
    """
    checks = _validate_fhir_resource(params.resource_json)
    passed = sum(1 for c in checks if c["passed"])
    lines = [f"{passed}/{len(checks)} checks passed\n"]
    for c in checks:
        status = "PASS" if c["passed"] else "FAIL"
        lines.append(f"[{status}] {c['check']}: {c['detail']}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Tool: generate a synthetic FHIR test fixture
# ---------------------------------------------------------------------------

class GenerateFixtureInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    resource_type: str = Field(
        ...,
        description="FHIR resource type to generate, e.g. 'Patient', 'Observation', 'Condition'",
    )
    scenario: Optional[str] = Field(
        default=None,
        description="Optional short description of the test scenario, e.g. 'blood pressure reading' -- used only in the returned note, does not affect generated values",
    )


SYNTHETIC_TEMPLATES = {
    "Patient": lambda: {
        "resourceType": "Patient",
        "id": f"TEST-{uuid.uuid4().hex[:8]}",
        "identifier": [{"system": "urn:test:mrn", "value": f"TEST-MRN-{uuid.uuid4().hex[:6]}"}],
        "name": [{"family": "TestPatient", "given": ["Synthetic"]}],
        "gender": "unknown",
        "birthDate": "1990-01-01",
        "_note": "SYNTHETIC TEST DATA -- not a real patient",
    },
    "Observation": lambda: {
        "resourceType": "Observation",
        "id": f"TEST-{uuid.uuid4().hex[:8]}",
        "status": "final",
        "code": {
            "coding": [{"system": "http://loinc.org", "code": "85354-9", "display": "Blood pressure panel"}]
        },
        "subject": {"reference": f"Patient/TEST-{uuid.uuid4().hex[:8]}"},
        "effectiveDateTime": str(date.today()),
        "_note": "SYNTHETIC TEST DATA -- not a real observation",
    },
    "Condition": lambda: {
        "resourceType": "Condition",
        "id": f"TEST-{uuid.uuid4().hex[:8]}",
        "clinicalStatus": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/v3-ActCode", "code": "active"}]},
        "code": {"coding": [{"system": "http://snomed.info/sct", "code": "38341003", "display": "Hypertension"}]},
        "subject": {"reference": f"Patient/TEST-{uuid.uuid4().hex[:8]}"},
        "_note": "SYNTHETIC TEST DATA -- not a real condition",
    },
}


@mcp.tool(
    name="fhir_generate_test_fixture",
    annotations={
        "title": "Generate Synthetic FHIR Test Fixture",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": False,
        "openWorldHint": False,
    },
)
async def generate_test_fixture(params: GenerateFixtureInput) -> str:
    """Generate a synthetic (never-real) FHIR test fixture for a given resource type.

    All generated data uses obviously fake identifiers (TEST- prefixed)
    and placeholder values. Never generates or uses real patient data.

    Args:
        params (GenerateFixtureInput): resource_type (e.g. 'Patient',
            'Observation', 'Condition') and an optional scenario note.

    Returns:
        str: JSON-formatted synthetic fixture, or an error if the
            resource type is not supported by this generator.
    """
    template_fn = SYNTHETIC_TEMPLATES.get(params.resource_type)
    if template_fn is None:
        supported = ", ".join(SYNTHETIC_TEMPLATES.keys())
        return f"Error: no template for resource type '{params.resource_type}'. Supported types: {supported}"

    fixture = template_fn()
    note = f"# Scenario: {params.scenario}\n" if params.scenario else ""
    return f"{note}{json.dumps(fixture, indent=2)}"


# ---------------------------------------------------------------------------
# Tool: review code for HIPAA-unsafe logging of clinical data
# ---------------------------------------------------------------------------

class CheckLoggingInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    code_source: str = Field(
        ...,
        description="Source code to review for HIPAA-unsafe logging patterns",
        min_length=1,
    )


CLINICAL_RESOURCE_TYPES = [
    "Patient", "Observation", "Condition", "MedicationRequest",
    "AllergyIntolerance", "Encounter", "DiagnosticReport", "Immunization",
]


def _check_logging_safety(source: str) -> list[dict]:
    findings = []

    # Logging a full request/response body
    if re.search(r"(logger?\.(info|debug|warning|error))\([^)]*\b(request\.body|response\.json\(\)|req\.body|payload)\b", source):
        findings.append({
            "severity": "High",
            "issue": "Logging full request/response body",
            "risk": "If this endpoint handles clinical resources, this can write PHI to application logs in plaintext.",
            "fix": "Log only resourceType + id, or a redacted summary, not the full body.",
        })

    # Logging a variable that looks like it holds a clinical resource --
    # only flags when the variable is logged directly (e.g. logger.info(observation)),
    # NOT when only an attribute of it is logged (e.g. logger.info(observation.id),
    # which is the safe pattern of logging just an identifier).
    for resource_type in CLINICAL_RESOURCE_TYPES:
        var_pattern = rf"({resource_type.lower()}|{resource_type})\b(?!\.\w)"
        pattern = rf"(logger?\.(info|debug|warning|error))\([^)]*{var_pattern}[^)]*\)"
        match = re.search(pattern, source)
        if match:
            findings.append({
                "severity": "High",
                "issue": f"Possible logging of a {resource_type} resource or variable",
                "risk": f"{resource_type} resources typically contain PHI (names, DOB, clinical data) -- logging them in plaintext risks a HIPAA violation.",
                "fix": f"Log only the resource id and type, not the full {resource_type} object.",
            })
            break  # one finding is enough signal, avoid duplicate noise

    # Exception handlers that log the raw exception including request context
    if re.search(r"except.*:\s*\n\s*(logger?\.(error|exception))\([^)]*\b(request|payload|body)\b", source, re.DOTALL):
        findings.append({
            "severity": "Medium",
            "issue": "Exception handler logs raw request context",
            "risk": "Error tracking tools (e.g. Sentry) can end up storing PHI if exception handlers log full request bodies.",
            "fix": "Scrub PHI fields before logging in exception handlers, or log only a request ID for correlation.",
        })

    if not findings:
        findings.append({
            "severity": "Info",
            "issue": "No obvious unsafe logging patterns detected",
            "risk": "N/A",
            "fix": "Still recommend manual review -- these checks are pattern-based, not exhaustive.",
        })

    return findings


@mcp.tool(
    name="fhir_check_hipaa_safe_logging",
    annotations={
        "title": "Check HIPAA-Safe Logging",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
async def check_hipaa_safe_logging(params: CheckLoggingInput) -> str:
    """Review code for logging patterns that could leak PHI (Protected Health Information) into application logs or error trackers.

    Checks for: logging full request/response bodies, logging variables
    that appear to hold clinical FHIR resources (Patient, Observation,
    Condition, etc.), and exception handlers that log raw request context.

    Args:
        params (CheckLoggingInput): code_source, the source code to review.

    Returns:
        str: Formatted findings with severity, risk, and suggested fix.
    """
    findings = _check_logging_safety(params.code_source)
    lines = [f"Found {len(findings)} finding(s):\n"]
    for f in findings:
        lines.append(f"[{f['severity']}] {f['issue']}")
        if f["risk"] != "N/A":
            lines.append(f"  Risk: {f['risk']}")
            lines.append(f"  Fix: {f['fix']}")
        lines.append("")
    return "\n".join(lines)


if __name__ == "__main__":
    mcp.run()
