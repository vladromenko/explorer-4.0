"""Run the actual manufacturer C functions offline when the source archive is supplied."""
import os
from pathlib import Path
import pytest
from scripts.verify_tank_firmware import verify


def test_rrclite_exact_source_stop_at_rest_preserves_moving_control():
    source=os.environ.get('RRCLITE_SOURCE_ZIP')
    if not source:pytest.skip('RRCLITE_SOURCE_ZIP must name the privately preserved manufacturer archive')
    result=verify(Path(source))
    assert result=={'status':'PASS_OFFLINE_PRODUCTION_FUNCTIONS','rest_cases':16,
                   'unchanged_cases':680,'moving_zero_cases':120,'restart_cases':8,
                   'hardware_opened':False,'firmware_flashed':False}
