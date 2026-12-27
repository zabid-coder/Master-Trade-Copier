import unittest

from trade_copier.runtime_config import TelegramRuntimeSettings, default_data_dir, parse_telegram_chats


class TelegramRuntimeSettingsTests(unittest.TestCase):
    def test_parses_numeric_ids_and_usernames(self) -> None:
        self.assertEqual(parse_telegram_chats("-100123, @gold_desk,signals"), (-100123, "@gold_desk", "signals"))

    def test_requires_application_credentials(self) -> None:
        with self.assertRaises(RuntimeError):
            TelegramRuntimeSettings.from_environment({})

    def test_uses_windows_local_app_data_for_runtime_files(self) -> None:
        path = default_data_dir(
            {"LOCALAPPDATA": "C:/Users/Test/AppData/Local"},
            platform_name="nt",
        )
        self.assertIn("MasterTradeCopier", str(path))

    def test_builds_settings_from_explicit_environment(self) -> None:
        values = {
            "MTC_TELEGRAM_API_ID": "12345",
            "MTC_TELEGRAM_API_HASH": "secret",
            "MTC_TELEGRAM_CHATS": "@gold_desk",
            "MTC_TELEGRAM_SESSION": "runtime/test_session",
        }
        settings = TelegramRuntimeSettings.from_environment(values, require_chats=True)
        self.assertEqual(settings.api_id, 12345)
        self.assertEqual(settings.chats, ("@gold_desk",))
        self.assertEqual(settings.session_path.as_posix(), "runtime/test_session")


if __name__ == "__main__":
    unittest.main()
