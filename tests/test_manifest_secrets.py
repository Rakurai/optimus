"""The manifest declares one list of required environment names and reads nothing else."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from clo.models.manifest import Manifest

BASE = {"id": "p", "name": "P"}


def test_the_secrets_model_is_the_single_required_list() -> None:
    manifest = Manifest.model_validate({**BASE, "secrets": {"required": ["A_KEY", "B_KEY"]}})

    assert manifest.secrets.model_dump() == {"required": ["A_KEY", "B_KEY"]}
    assert Manifest.model_validate(BASE).secrets.model_dump() == {"required": []}


def test_the_keys_of_the_old_shape_are_not_read_in_any_form() -> None:
    old = {
        "required": ["A_KEY"],
        "optional": ["B_KEY"],
        "scaffold": ["C_KEY"],
        "evaluator": {"required": ["D_KEY"], "optional": ["E_KEY"]},
        "standalone_run_id": "F_KEY",
    }

    manifest = Manifest.model_validate({**BASE, "secrets": old})

    assert manifest.secrets.model_dump() == {"required": ["A_KEY"]}


@pytest.mark.parametrize("name", ["1LEADING_DIGIT", "HAS-DASH", "has space", ""])
def test_a_name_that_is_not_an_environment_name_is_refused_once(name: str) -> None:
    with pytest.raises(ValidationError) as refused:
        Manifest.model_validate({**BASE, "secrets": {"required": ["OK_KEY", name]}})

    assert str(refused.value).count("is not a valid environment variable name") == 1
    assert "OK_KEY" not in str(refused.value)


@pytest.mark.parametrize("name", ["lower_case", "_UNDERSCORE", "AWS_PROFILE", "ANTHROPIC_API_KEY"])
def test_any_ordinary_environment_name_is_accepted_including_the_optimizers_own(name: str) -> None:
    manifest = Manifest.model_validate({**BASE, "secrets": {"required": [name]}})

    assert manifest.secrets.required == [name]
