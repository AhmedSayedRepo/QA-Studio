"""The output language picked in Setup is used by what starts next, also when no
run of the Run screen has told the engine about it."""
import types
import unittest
from unittest import mock

try:
    import main
except Exception:  # pragma: no cover - flet is installed on dev PCs
    main = None


@unittest.skipIf(main is None, "flet not importable")
class Picked(unittest.TestCase):
    def app(self, **kw):
        nothing = lambda *a, **k: None      # noqa: E731
        return types.SimpleNamespace(lang="en", run_lang="ar", creds={}, _bg=lambda fn: fn(), _unbusy=nothing, _busy=nothing,
                                     _err=nothing, _toast=nothing, tool="titles", project="P", plan_id=1, story_ids=[2], emails="", **kw)

    def test_a_remote_run_is_queued_in_it(self):
        with mock.patch.object(main.E, "OUTPUT_LANG", "en"), \
                mock.patch.object(main.auth, "remote_credentials_status", return_value={"has_key": True, "has_pat": True}), \
                mock.patch.object(main.backend_setup, "active", return_value="azure"), \
                mock.patch.object(main.auth, "enqueue_remote_run", return_value=(False, "stop here")) as queue:
            main.QAStudio._start_remote_run(self.app())
        self.assertEqual(queue.call_args.kwargs["output_lang"], "ar")

    def test_generate_uses_it(self):
        app = self.app(_auto_running=False, _auto_selected=[], auto_source_mode="backend")
        with mock.patch.object(main.E, "OUTPUT_LANG", "en"), \
                mock.patch.object(main.platform_caps, "automation_is_remote", return_value=False), \
                mock.patch.object(main.backend_setup, "automation_uses_file_source", return_value=False):
            main.QAStudio._start_automation(app)        # stops: no story is picked
            self.assertEqual(main.E.OUTPUT_LANG, "ar")


if __name__ == "__main__":
    unittest.main()
