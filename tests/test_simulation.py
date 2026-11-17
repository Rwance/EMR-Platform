"""验证生成可复现、参考隔离、不会覆盖目录，或冒充实测标定。"""
import json

import pytest

from simulation.generate import generate


def test_repeatable_and_reference_is_separated(tmp_path):
    first, second = tmp_path/'a', tmp_path/'b'
    a, b = generate(first, 42, 3), generate(second, 42, 3)
    assert a == b
    assert a['counts'] == {'field': 15, 'spectrum': 15, 'locations': 3}
    for path in (first/'observations').glob('*.json'):
        document = json.loads(path.read_text('utf-8'))
        assert document['source_type'] == 'simulation'
        assert 'reference' not in document and 'truth' not in document
    field = json.loads((first/'observations/field.json').read_text('utf-8'))['records']
    assert all(row['quality'] & 4 for row in field)
    assert all(row['calibration_basis'] == 'simulation_uncalibrated' for row in field)


def test_no_overwrite_or_invalid_duration(tmp_path):
    path = tmp_path/'output'
    generate(path, 42, 1)
    before = (path/'manifest.json').read_bytes()
    with pytest.raises(FileExistsError):
        generate(path, 43, 1)
    assert (path/'manifest.json').read_bytes() == before
    with pytest.raises(ValueError):
        generate(tmp_path/'invalid', 42, 0)
    assert not (tmp_path/'invalid').exists()
