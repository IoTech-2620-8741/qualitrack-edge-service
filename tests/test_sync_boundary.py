import re
import unittest
from pathlib import Path


class ContextDependencyTestCase(unittest.TestCase):
    """Checks the dependency rules between the bounded contexts.

    Tracking must not depend on Sync, and Sync may use the model and contracts
    of Tracking but not its infrastructure or interfaces (ADR-0015). No other
    context depends on the dashboard, and the dashboard reaches the other
    contexts only from its anti-corruption layers (ADR-0019).
    """

    def test_tracking_does_not_depend_on_sync(self):
        """No module of Tracking imports Sync."""
        tracking = Path(__file__).resolve().parent.parent / "tracking"

        dependent = [
            str(module.relative_to(tracking.parent))
            for module in sorted(tracking.rglob("*.py"))
            if re.search(r"^\s*(from|import)\s+sync\b", module.read_text(), re.MULTILINE)
        ]

        self.assertEqual(dependent, [])

    def test_sync_uses_the_model_of_tracking_but_not_its_infrastructure(self):
        """No module of Sync imports the infrastructure or interfaces of Tracking."""
        sync = Path(__file__).resolve().parent.parent / "sync"

        dependent = [
            str(module.relative_to(sync.parent))
            for module in sorted(sync.rglob("*.py"))
            if re.search(r"^\s*(from|import)\s+tracking\.(infrastructure|interfaces)\b",
                         module.read_text(), re.MULTILINE)
        ]

        self.assertEqual(dependent, [])

    def test_no_context_depends_on_the_dashboard(self):
        """No module of IAM, Tracking, Sync or Shared imports the dashboard."""
        root = Path(__file__).resolve().parent.parent

        dependent = [
            str(module.relative_to(root))
            for context in ("iam", "tracking", "sync", "shared")
            for module in sorted((root / context).rglob("*.py"))
            if re.search(r"^\s*(from|import)\s+dashboard\b", module.read_text(), re.MULTILINE)
        ]

        self.assertEqual(dependent, [])

    def test_the_dashboard_uses_no_infrastructure_of_other_contexts(self):
        """No module of the dashboard imports the infrastructure of IAM, Tracking or Sync."""
        dashboard = Path(__file__).resolve().parent.parent / "dashboard"

        dependent = [
            str(module.relative_to(dashboard.parent))
            for module in sorted(dashboard.rglob("*.py"))
            if re.search(r"^\s*(from|import)\s+(iam|tracking|sync)\.infrastructure\b",
                         module.read_text(), re.MULTILINE)
        ]

        self.assertEqual(dependent, [])

    def test_the_dashboard_reaches_other_contexts_only_from_its_integration_layer(self):
        """Only dashboard/integration imports IAM, Tracking or Sync, and only their application layer."""
        dashboard = Path(__file__).resolve().parent.parent / "dashboard"
        imports = re.compile(r"^\s*(from|import)\s+(iam|tracking|sync)\.(\w+)", re.MULTILINE)

        dependent = [
            f"{module.relative_to(dashboard.parent)} -> {match.group(2)}.{match.group(3)}"
            for module in sorted(dashboard.rglob("*.py"))
            for match in imports.finditer(module.read_text())
            if module.parent.name != "integration" or match.group(3) != "application"
        ]

        self.assertEqual(dependent, [])


if __name__ == "__main__":
    unittest.main()
