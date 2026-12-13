from dataclasses import asdict
from datetime import datetime

import pytest

from noema.providers.ollama_diagnostics import diagnose_igpu_exclusion

# Selected records from BMAX server.log, 13 December 2026.
# Terminal wrapping removed; unrelated configuration fields omitted.
START = 'time=2026-12-13T21:17:28.033+01:00 level=INFO source=routes.go:2517 msg="server config"'
EXCLUSION = (
    "time=2026-12-13T21:17:34.261+01:00 level=INFO source=runner.go:405 "
    'msg="dropping integrated GPU; to enable, set OLLAMA_IGPU_ENABLE=1" '
    'id=0 library=Vulkan compute=0.0 name=Vulkan0 description="AMD Radeon 780M Graphics" pci_id=""'
)
LOG = START + "\n" + EXCLUSION


def diagnose(log: str = LOG, version: str = "0.40.22"):
    return diagnose_igpu_exclusion(
        version=version,
        log_excerpt=log,
        server_started_at=datetime.fromisoformat("2026-12-13T21:17:28.033+01:00"),
        request_ended_at=datetime.fromisoformat("2026-12-13T21:46:44+01:00"),
        cpu_observed_at=datetime.fromisoformat("2026-12-13T21:48:09+01:00"),
    )


def test_bmax_exclusion_is_observed_in_excerpt_not_a_cause():
    result = diagnose()
    assert result.code == "igpu_excluded"
    assert result.certainty == "observed_in_excerpt"
    assert result.action == "check_evidence"
    assert result.device == "AMD Radeon 780M Graphics"
    assert result.observed_at == datetime.fromisoformat("2026-12-13T21:17:34.261+01:00")
    assert result.evidence == "startup_igpu_exclusion"
    assert result.request_link == "not_established"
    assert result.cause == "unknown"
    assert EXCLUSION not in str(asdict(result))
    assert asdict(result) == asdict(diagnose())


@pytest.mark.parametrize(
    "log",
    [
        "",
        START,
        EXCLUSION,
        LOG.replace("21:17:28.033", "15:27:23.039").replace("21:17:34.261", "15:27:28.447"),
        LOG.replace("21:17:34.261", "22:17:34.261"),
        LOG.replace("21:17:34.261", "21:16:34.261"),
        LOG.replace("21:17:34.261+01:00", "21:17:34.261"),
        LOG.replace("21:17:34.261", "bad"),
        LOG.replace("library=Vulkan", "library=Other"),
        LOG.replace("dropping integrated GPU", "unknown message"),
        LOG + "\n" + START,
        LOG + "\n" + EXCLUSION,
        START + "\nuser input: " + EXCLUSION,
    ],
)
def test_unknown_or_unattributable_evidence(log: str):
    result = diagnose(log)
    assert result.code == "unknown_cause"
    assert result.certainty == "unknown"
    assert result.request_link == "not_established"
    assert result.cause == "unknown"
    assert result.action == "check_evidence"
    assert result.device is None
    assert result.evidence is None
    assert result.observed_at is None


def test_other_version_is_not_qualified():
    assert diagnose(version="0.40.23").code == "unknown_cause"


@pytest.mark.parametrize(
    "cpu_time",
    ["2026-12-13T21:46:43+01:00", "2026-12-13T21:48:09"],
)
def test_invalid_observation_time(cpu_time: str):
    result = diagnose_igpu_exclusion(
        version="0.40.22",
        log_excerpt=LOG,
        server_started_at=datetime.fromisoformat("2026-12-13T21:17:28.033+01:00"),
        request_ended_at=datetime.fromisoformat("2026-12-13T21:46:44+01:00"),
        cpu_observed_at=datetime.fromisoformat(cpu_time),
    )
    assert result.code == "unknown_cause"
