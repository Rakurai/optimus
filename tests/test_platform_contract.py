"""The platform contract (#101 R1, R2): one adapter, guidance without a role, a role-free Check.

Discovery and refusal run through ``load_adapter`` and through ``clo optimize`` against the
loopback stub gateway with its egress trap. The adapters are in
``tests/fixtures/platform_adapters.py``.
"""

from __future__ import annotations

import json
from importlib.metadata import EntryPoint
from pathlib import Path

import pytest

import clo.adapters
import clo.adapters.base
import clo.adapters.registry as registry
import clo.models.abandon_envelope
from clo.adapters.base import PlatformAdapter
from clo.adapters.base_adapter import BasePlatformAdapter
from clo.adapters.cli_subprocess import CLISubprocessAdapter
from clo.adapters.registry import AdapterLoadError, load_adapter
from clo.core.git_ops import add_and_commit
from clo.models.manifest import Manifest
from clo.models.policy import Policy
from tests.fixtures.platform_adapters import GUIDANCE, PRIVATE_VALUE, ExecutionOnly
from tests.git_record_support import Plugin, git, seed_plugin, steps
from tests.scripted_run import optimize_cli, scripted_run

MODULE = "tests.fixtures.platform_adapters"


def _manifest(platform: str | None = None, **changes: object) -> Manifest:
    data: dict[str, object] = {
        "id": "p",
        "name": "p",
        "runtime": {"type": "cli", "entrypoint": "python plugin/run.py"},
        "evaluation": {"evaluator": "clo/evaluator.py"},
        "surface": [],
    }
    if platform is not None:
        data["platform"] = platform
    data.update(changes)
    return Manifest.model_validate(data)


def _policy(**changes: object) -> Policy:
    return Policy.model_validate({"objective": {"primary_metric": "score"}, **changes})


def _install_entry_point(monkeypatch: pytest.MonkeyPatch, name: str, target: str) -> None:
    point = EntryPoint(name=name, value=f"{MODULE}:{target}", group="clo.platforms")
    monkeypatch.setattr(registry, "entry_points", lambda group: [point])


class TestDiscoveryAndPlatformOwnedSettings:
    """R1: the built-in adapter, an explicit module and class, and an installed entry point."""

    def test_the_built_in_adapter_is_used_when_no_platform_is_named(self) -> None:
        assert isinstance(load_adapter(_manifest()), CLISubprocessAdapter)

    def test_an_explicit_module_and_class_is_loaded_and_its_guidance_is_the_adapters_own(
        self,
    ) -> None:
        adapter = load_adapter(_manifest(f"{MODULE}:WellFormed"))

        assert adapter.prompt_fragment() == GUIDANCE

    def test_an_installed_entry_point_is_loaded(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _install_entry_point(monkeypatch, "wellformed", "WellFormed")

        adapter = load_adapter(_manifest("wellformed"))

        assert adapter.prompt_fragment() == GUIDANCE

    @pytest.mark.parametrize("route", ["explicit", "entry-point"])
    def test_a_plugin_temperature_the_platform_owns_is_validated_by_its_schema(
        self, monkeypatch: pytest.MonkeyPatch, route: str
    ) -> None:
        if route == "entry-point":
            _install_entry_point(monkeypatch, "wellformed", "WellFormed")
            manifest = _manifest("wellformed")
        else:
            manifest = _manifest(f"{MODULE}:WellFormed")

        load_adapter(manifest, _policy(platform_policy={"temperature": 0.3}))
        with pytest.raises(AdapterLoadError, match="platform_policy"):
            load_adapter(manifest, _policy(platform_policy={"temperature": "hot"}))

    def test_a_bad_platform_configuration_is_rejected_without_echoing_its_value(self) -> None:
        manifest = _manifest(
            f"{MODULE}:WellFormed", platform_config={"endpoint": {"nested": PRIVATE_VALUE}}
        )

        with pytest.raises(AdapterLoadError) as raised:
            load_adapter(manifest)

        assert "platform_config" in str(raised.value)
        assert "endpoint" in str(raised.value)
        assert PRIVATE_VALUE not in str(raised.value)

    def test_a_custom_validator_that_echoes_its_input_cannot_leak_it_into_the_diagnostic(
        self,
    ) -> None:
        manifest = _manifest(
            f"{MODULE}:EchoingSchemaAdapter", platform_config={"endpoint": PRIVATE_VALUE}
        )

        with pytest.raises(AdapterLoadError) as raised:
            load_adapter(manifest)

        assert "platform_config" in str(raised.value)
        assert "endpoint" in str(raised.value)
        assert PRIVATE_VALUE not in str(raised.value)

    def test_an_unknown_key_the_user_supplied_is_not_relayed_by_name(self) -> None:
        policy = _policy(platform_policy={PRIVATE_VALUE: 1})

        with pytest.raises(AdapterLoadError) as raised:
            load_adapter(_manifest(f"{MODULE}:EchoingSchemaAdapter"), policy)

        assert "platform_policy" in str(raised.value)
        assert PRIVATE_VALUE not in str(raised.value)


class TestIncompatibleHooksAreRefusedBeforeAnyWork:
    """R1: a required-role fragment and an obsolete precheck fail clearly; intentionally empty
    hooks do not."""

    def test_a_fragment_that_requires_a_role_is_refused_naming_the_adapter_and_the_signature(
        self,
    ) -> None:
        with pytest.raises(AdapterLoadError) as raised:
            load_adapter(_manifest(f"{MODULE}:RequiredRoleFragment"))

        message = str(raised.value)
        assert "RequiredRoleFragment" in message
        assert "prompt_fragment(self)" in message

    def test_a_required_role_fragment_is_refused_through_an_entry_point_too(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _install_entry_point(monkeypatch, "needs-role", "RequiredRoleFragment")

        with pytest.raises(AdapterLoadError, match="RequiredRoleFragment"):
            load_adapter(_manifest("needs-role"))

    def test_an_obsolete_precheck_hidden_by_the_inherited_empty_check_is_refused(self) -> None:
        with pytest.raises(AdapterLoadError) as raised:
            load_adapter(_manifest(f"{MODULE}:ObsoletePrecheck"))

        message = str(raised.value)
        assert "ObsoletePrecheck" in message
        assert "proposer_precheck" in message
        assert "check(" in message

    @pytest.mark.parametrize(
        ("adapter", "signature"),
        [
            ("KeywordOnlyRoleFragment", "prompt_fragment(self)"),
            ("NonCallableFragment", "prompt_fragment(self)"),
            ("TooManyCheckArguments", "check(self, diff, context)"),
            ("TooFewCheckArguments", "check(self, diff, context)"),
            ("NonCallableCheck", "check(self, diff, context)"),
        ],
    )
    def test_a_hook_the_platform_cannot_call_as_published_is_refused(
        self, adapter: str, signature: str
    ) -> None:
        with pytest.raises(AdapterLoadError) as raised:
            load_adapter(_manifest(f"{MODULE}:{adapter}"))

        assert adapter in str(raised.value)
        assert signature in str(raised.value)

    def test_hooks_accepting_the_call_through_variadic_parameters_are_accepted(self) -> None:
        assert load_adapter(_manifest(f"{MODULE}:VariadicHooks")).prompt_fragment() == GUIDANCE

    def test_discovery_never_calls_a_hook(self, monkeypatch: pytest.MonkeyPatch) -> None:
        calls: list[str] = []

        def fragment(self: object) -> str:
            calls.append("fragment")
            return ""

        def check(self: object, diff: str, context: object) -> list[object]:
            calls.append("check")
            return []

        monkeypatch.setattr(ExecutionOnly, "prompt_fragment", fragment, raising=False)
        monkeypatch.setattr(ExecutionOnly, "check", check, raising=False)

        load_adapter(_manifest(f"{MODULE}:ExecutionOnly"))

        assert calls == []

    def test_hooks_that_are_intentionally_empty_are_accepted(self) -> None:
        adapter = load_adapter(_manifest(f"{MODULE}:IntentionallyEmpty"))

        assert adapter.prompt_fragment() == ""

    def test_an_adapter_that_implements_only_the_published_contract_is_accepted(self) -> None:
        adapter = load_adapter(
            _manifest("tests.fixtures.conversation_adapter:ContractOnlyAdapter")
        )

        assert adapter.prompt_fragment() == ""

    @pytest.mark.parametrize("adapter", ["RequiredRoleFragment", "ObsoletePrecheck"])
    def test_optimize_refuses_before_any_branch_worktree_or_model_request(
        self, tmp_path: Path, adapter: str
    ) -> None:
        plugin = _plugin_with(tmp_path, f"{MODULE}:{adapter}")

        with scripted_run(plugin, {"exp-001": [steps(7)]}) as run:
            done = optimize_cli(plugin, "--run-id", "run-refused", "--output", "json")

        assert done.exit_code == 1
        errors = [json.loads(line) for line in done.stderr.splitlines() if line.startswith("{")]
        assert [e["code"] for e in errors] == ["ADAPTER_LOAD_FAILED"]
        assert adapter in str(errors[0]["message"])
        assert git("branch", "--list", "clo/experiments/*", cwd=plugin.repo) == ""
        assert not (plugin.repo / ".clo-worktrees").exists()
        assert run.requests == 0


def _plugin_with(tmp_path: Path, platform: str) -> Plugin:
    plugin = seed_plugin(tmp_path / "p", max_iterations=1)
    path = plugin.repo / "clo" / "manifest.json"
    manifest = json.loads(path.read_text())
    manifest["platform"] = platform
    path.write_text(json.dumps(manifest, indent=2))
    add_and_commit("select platform", cwd=plugin.repo)
    return plugin


class TestTheContractCarriesNoRole:
    """R2: ``AgentRole``, ``ProposerCheckObjection`` and every role argument are gone."""

    def test_the_role_type_is_not_published(self) -> None:
        assert not hasattr(clo.adapters, "AgentRole")
        assert not hasattr(clo.adapters.base, "AgentRole")

    def test_the_proposer_objection_type_and_its_aliases_are_not_published(self) -> None:
        assert not hasattr(clo.adapters.base, "ProposerCheckObjection")
        assert not hasattr(clo.models.abandon_envelope, "ProposerCheckObjection")

    @pytest.mark.parametrize("adapter", [BasePlatformAdapter, CLISubprocessAdapter])
    def test_the_fragment_hook_of_the_shipped_adapters_accepts_no_role(
        self, adapter: type[BasePlatformAdapter]
    ) -> None:
        instance = adapter() if adapter is CLISubprocessAdapter else ExecutionOnly()

        assert instance.prompt_fragment() == ""
        with pytest.raises(TypeError):
            instance.prompt_fragment("patch_proposer")  # type: ignore[call-arg]

    def test_the_published_protocol_declares_the_fragment_hook_without_a_role(self) -> None:
        import inspect

        parameters = list(inspect.signature(PlatformAdapter.prompt_fragment).parameters)

        assert parameters == ["self"]

    def test_a_check_objection_carries_a_severity_and_a_message_and_no_role(self) -> None:
        """Interface prerequisite: fails with an import error until the role-free value exists."""
        from clo.models.abandon_envelope import ProposerCheckBurnoutPayload
        from clo.models.conversation import CheckObjection

        objection = CheckObjection(severity="low", message="tighten the wording")
        payload = ProposerCheckBurnoutPayload(
            objections=[objection], objection_counts={"low": 1}, proposer_attempts=3
        )

        assert payload.objections == [objection]
        assert set(CheckObjection.model_fields) == {"severity", "message"}
