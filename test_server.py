"""
test_server.py

Tests the pure analysis/generation functions directly.

Run: pytest -v
"""

import json
import pytest

import server


# --- Resource validation ----------------------------------------------

def test_valid_observation_passes_all_checks():
    resource = {
        "resourceType": "Observation",
        "id": "obs-1",
        "status": "final",
        "code": {"coding": [{"system": "http://loinc.org", "code": "85354-9"}]},
        "subject": {"reference": "Patient/pat-1"},
    }
    checks = server._validate_fhir_resource(json.dumps(resource))
    assert all(c["passed"] for c in checks)


def test_missing_resource_type_fails():
    resource = {"id": "x"}
    checks = server._validate_fhir_resource(json.dumps(resource))
    rt_check = next(c for c in checks if c["check"] == "resourceType present")
    assert rt_check["passed"] is False


def test_missing_required_field_fails():
    resource = {"resourceType": "Observation", "code": {"coding": []}}  # missing status
    checks = server._validate_fhir_resource(json.dumps(resource))
    status_check = next(c for c in checks if "status" in c["check"])
    assert status_check["passed"] is False


def test_malformed_reference_detected():
    resource = {
        "resourceType": "Observation",
        "status": "final",
        "code": {"coding": []},
        "subject": {"reference": "not-a-valid-reference"},
    }
    checks = server._validate_fhir_resource(json.dumps(resource))
    ref_check = next(c for c in checks if "reference" in c["check"])
    assert ref_check["passed"] is False


def test_unknown_coding_system_flagged():
    resource = {
        "resourceType": "Observation",
        "status": "final",
        "code": {"coding": [{"system": "http://made-up-system.example.com", "code": "123"}]},
    }
    checks = server._validate_fhir_resource(json.dumps(resource))
    coding_check = next(c for c in checks if "coding system" in c["check"])
    assert coding_check["passed"] is False


def test_invalid_json_returns_single_failure():
    checks = server._validate_fhir_resource("{not valid json")
    assert len(checks) == 1
    assert checks[0]["passed"] is False


def test_patient_with_no_name_or_identifier_flagged():
    resource = {"resourceType": "Patient", "gender": "unknown"}
    checks = server._validate_fhir_resource(json.dumps(resource))
    patient_check = next(c for c in checks if "identifier or name" in c["check"])
    assert patient_check["passed"] is False


# --- Synthetic fixture generation ---------------------------------------

@pytest.mark.asyncio
async def test_generate_patient_fixture_is_synthetic():
    params = server.GenerateFixtureInput(resource_type="Patient")
    result = await server.generate_test_fixture(params)
    assert "TEST-" in result
    assert "SYNTHETIC" in result
    # Should be valid JSON once the optional scenario comment line is stripped
    json_part = "\n".join(line for line in result.split("\n") if not line.startswith("#"))
    parsed = json.loads(json_part)
    assert parsed["resourceType"] == "Patient"


@pytest.mark.asyncio
async def test_generate_fixture_unsupported_type_errors():
    params = server.GenerateFixtureInput(resource_type="Immunization")
    result = await server.generate_test_fixture(params)
    assert "Error" in result
    assert "no template" in result


@pytest.mark.asyncio
async def test_generate_observation_fixture_has_valid_coding():
    params = server.GenerateFixtureInput(resource_type="Observation", scenario="blood pressure reading")
    result = await server.generate_test_fixture(params)
    json_part = "\n".join(line for line in result.split("\n") if not line.startswith("#"))
    parsed = json.loads(json_part)
    system = parsed["code"]["coding"][0]["system"]
    assert system in server.KNOWN_CODING_SYSTEMS


# --- HIPAA-safe logging review -------------------------------------------

def test_detects_full_request_body_logging():
    source = '''
def handle_request(request):
    logger.info(request.body)
    return process(request)
'''
    findings = server._check_logging_safety(source)
    issues = [f["issue"] for f in findings]
    assert any("full request/response body" in i for i in issues)


def test_detects_clinical_resource_variable_logging():
    source = '''
def save_observation(observation):
    logger.debug(observation)
    db.save(observation)
'''
    findings = server._check_logging_safety(source)
    issues = [f["issue"] for f in findings]
    assert any("Observation" in i for i in issues)


def test_clean_logging_code_has_no_findings():
    source = '''
def save_record(observation):
    logger.info(f"Saved resource id={observation.id}")
    db.save(observation)
'''
    findings = server._check_logging_safety(source)
    severities = [f["severity"] for f in findings]
    assert all(s == "Info" for s in severities)
