"""The blueprints load, and with inputs filled in they are valid automation configs."""

from pathlib import Path

import pytest
from homeassistant.components.automation.config import AUTOMATION_BLUEPRINT_SCHEMA, PLATFORM_SCHEMA
from homeassistant.components.blueprint import models
from homeassistant.util.yaml import load_yaml

BLUEPRINTS = sorted((Path(__file__).parent.parent / "blueprints/automation/laundry_booking").glob("*.yaml"))


@pytest.mark.parametrize("path", BLUEPRINTS, ids=lambda p: p.name)
def test_blueprint_is_valid(path):
    bp = models.Blueprint(load_yaml(path), expected_domain="automation", schema=AUTOMATION_BLUEPRINT_SCHEMA)
    inputs = {"notify_device": "0123456789abcdef"}
    filled = models.BlueprintInputs(bp, {"use_blueprint": {"path": path.name, "input": inputs}})
    filled.validate()
    PLATFORM_SCHEMA(filled.async_substitute())
