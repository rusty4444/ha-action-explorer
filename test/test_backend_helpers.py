import asyncio
import importlib
import json
import sys
import types
import unittest

try:
    import yaml
except ImportError:  # PyYAML is optional; HA itself ships it
    yaml = None


def install_homeassistant_stubs():
    aiohttp = types.ModuleType("aiohttp")
    web = types.SimpleNamespace(Request=object, Response=object)
    aiohttp.web = web

    homeassistant = types.ModuleType("homeassistant")
    components = types.ModuleType("homeassistant.components")
    frontend = types.ModuleType("homeassistant.components.frontend")
    panel_custom = types.ModuleType("homeassistant.components.panel_custom")
    http = types.ModuleType("homeassistant.components.http")
    config_entries = types.ModuleType("homeassistant.config_entries")
    core = types.ModuleType("homeassistant.core")
    helpers = types.ModuleType("homeassistant.helpers")
    entity_registry = types.ModuleType("homeassistant.helpers.entity_registry")

    class HomeAssistantView:
        pass

    class StaticPathConfig:
        def __init__(self, *args, **kwargs):
            self.args = args
            self.kwargs = kwargs

    class ConfigEntry:
        pass

    class HomeAssistant:
        pass

    http.HomeAssistantView = HomeAssistantView
    http.StaticPathConfig = StaticPathConfig
    config_entries.ConfigEntry = ConfigEntry
    core.HomeAssistant = HomeAssistant
    frontend.async_remove_panel = lambda *args, **kwargs: None
    panel_custom.async_register_panel = lambda *args, **kwargs: None
    entity_registry.async_get = lambda hass: None

    sys.modules.update(
        {
            "aiohttp": aiohttp,
            "homeassistant": homeassistant,
            "homeassistant.components": components,
            "homeassistant.components.frontend": frontend,
            "homeassistant.components.panel_custom": panel_custom,
            "homeassistant.components.http": http,
            "homeassistant.config_entries": config_entries,
            "homeassistant.core": core,
            "homeassistant.helpers": helpers,
            "homeassistant.helpers.entity_registry": entity_registry,
        }
    )


class BackendHelperTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        install_homeassistant_stubs()
        cls.module = importlib.import_module("custom_components.action_explorer")

    def test_serialise_service_accepts_home_assistant_service_objects(self):
        service = object()
        result = self.module._serialise_service("light", "turn_on", service)
        self.assertEqual(result["service"], "light.turn_on")
        self.assertEqual(result["name"], "Turn On")
        self.assertTrue(result["recommended"])
        self.assertEqual(result["fields"], {})
        self.assertEqual(result["example_data"], {"brightness_pct": 70})

    def test_serialise_service_accepts_description_dicts(self):
        result = self.module._serialise_service(
            "cover",
            "set_cover_position",
            {"name": "Set position", "description": "Move cover", "fields": {"position": {}}},
        )
        self.assertEqual(result["name"], "Set position")
        self.assertEqual(result["description"], "Move cover")
        self.assertEqual(result["fields"], {"position": {}})

    def test_service_call_yaml_quotes_edge_case_strings(self):
        yaml = self.module._service_call_yaml(
            "Test quotes",
            "climate.living_room",
            "climate.set_hvac_mode",
            {"hvac_mode": "don't cool\nfast", "temperature": 21, "enabled": True, "preset": None},
        )
        self.assertIn('      hvac_mode: "don\'t cool\\nfast"', yaml)
        self.assertIn("      temperature: 21", yaml)
        self.assertIn("      enabled: true", yaml)
        self.assertIn("      preset: null", yaml)

    def test_service_call_yaml_quotes_alias_and_keys(self):
        yaml_text = self.module._service_call_yaml(
            "Evil: x\nmode: parallel # hidden",
            "light.kitchen",
            "light.turn_on",
            {"brightness\n    extra: 1": 1},
        )
        self.assertIn('alias: "Evil: x\\nmode: parallel # hidden"', yaml_text)
        self.assertIn('      "brightness\\n    extra: 1": 1', yaml_text)
        self.assertEqual(yaml_text.count("\nmode: "), 1)

    def test_service_call_yaml_keeps_nested_values(self):
        yaml_text = self.module._service_call_yaml(
            "Colour", "light.kitchen", "light.turn_on", {"rgb_color": [255, 0, 0], "opts": {"a": 1.5}}
        )
        self.assertIn("      rgb_color: [255, 0, 0]", yaml_text)
        self.assertIn('      opts: {"a": 1.5}', yaml_text)

    def test_service_call_yaml_quotes_yaml_boolean_keys(self):
        yaml_text = self.module._service_call_yaml("A", "light.kitchen", "light.turn_on", {"on": 1, "Off": 2})
        self.assertIn('      "on": 1', yaml_text)
        self.assertIn('      "Off": 2', yaml_text)

    @unittest.skipIf(yaml is None, "PyYAML not installed")
    def test_service_call_yaml_round_trips(self):
        data = {"rgb_color": [255, 0, 0], "message": "line1\nline2: # not a comment", "x: y": None, "on": True}
        alias = "Kitchen: evening # lights"
        parsed = yaml.safe_load(self.module._service_call_yaml(alias, "light.kitchen", "light.turn_on", data))
        self.assertEqual(parsed["alias"], alias)
        self.assertEqual(parsed["actions"][0]["data"], data)
        self.assertEqual(parsed["mode"], "single")


class FakeHttp:
    def __init__(self):
        self.static_calls = 0
        self.views = []

    async def async_register_static_paths(self, configs):
        self.static_calls += 1
        if self.static_calls > 1:
            raise RuntimeError("Added route will never be executed, method GET is already registered")

    def register_view(self, view):
        if view in self.views:
            raise RuntimeError("route already registered")
        self.views.append(view)


class FakeConfig:
    def path(self, *parts):
        return "/config/" + "/".join(parts)


class FakeHass:
    def __init__(self):
        self.data = {}
        self.http = FakeHttp()
        self.config = FakeConfig()


class SetupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        install_homeassistant_stubs()
        cls.module = importlib.import_module("custom_components.action_explorer")

    def test_reload_does_not_register_routes_twice(self):
        panels = []

        async def register_panel(hass, **kwargs):
            panels.append(kwargs["frontend_url_path"])

        original = self.module.panel_custom.async_register_panel
        self.module.panel_custom.async_register_panel = register_panel
        try:
            hass = FakeHass()
            entry = object()
            self.assertTrue(asyncio.run(self.module.async_setup_entry(hass, entry)))
            self.assertTrue(asyncio.run(self.module.async_unload_entry(hass, entry)))
            self.assertTrue(asyncio.run(self.module.async_setup_entry(hass, entry)))
        finally:
            self.module.panel_custom.async_register_panel = original
        self.assertEqual(hass.http.static_calls, 1)
        self.assertEqual(len(hass.http.views), 3)
        self.assertEqual(panels, ["action-explorer", "action-explorer"])


class FakeRequest:
    def __init__(self, payload):
        self.app = {"hass": types.SimpleNamespace(
            states=types.SimpleNamespace(get=lambda entity_id: types.SimpleNamespace(
                entity_id=entity_id, state="on", attributes={})),
            services=types.SimpleNamespace(has_service=lambda domain, service: True),
        )}
        self._payload = payload

    async def json(self):
        return json.loads(self._payload)


class AutomationViewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        install_homeassistant_stubs()
        cls.module = importlib.import_module("custom_components.action_explorer")

    def post(self, body):
        registry = types.SimpleNamespace(async_get=lambda entity_id: None)
        self.module.er.async_get = lambda hass: registry
        view = self.module.ActionExplorerAutomationView()
        view.json = lambda result, status_code=200: (status_code, result)
        return asyncio.run(view.post(FakeRequest(body)))

    def test_non_finite_service_data_rejected(self):
        status, result = self.post('{"entity_id": "light.k", "service": "light.turn_on", "service_data": {"b": NaN}}')
        self.assertEqual(status, 400)
        self.assertEqual(result["error"], "service_data_not_finite")

    def test_valid_request_returns_yaml(self):
        status, result = self.post('{"entity_id": "light.k", "service": "light.turn_on", "service_data": {"b": 5}}')
        self.assertEqual(status, 200)
        self.assertIn("      b: 5", result["automation_yaml"])


if __name__ == "__main__":
    unittest.main()
