# ------------------------------------------------------------------------------
# This test module verifies Telegram command parsing behaviour for backup and
# authentication triggers.
#
# Notes:
# https://core.telegram.org/bots/api#update
# ------------------------------------------------------------------------------

import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from tests._stubs import install_dependency_stubs

install_dependency_stubs()

from app import telegram_bot
from app.telegram_bot import (
    TelegramConfig,
    get_endpoint,
    parse_command,
    redact_token,
    response_is_ok,
    send_message_result,
)


# ------------------------------------------------------------------------------
# These tests cover username-prefixed command parsing and filtering rules.
# ------------------------------------------------------------------------------
class TestTelegramCommandParsing(unittest.TestCase):
# --------------------------------------------------------------------------
# This test confirms a correctly formatted backup command is parsed
# for the configured chat.
# --------------------------------------------------------------------------
    def test_parse_backup_command(self) -> None:
        UPDATE = {
            "update_id": 101,
            "message": {
                "chat": {"id": 12345},
                "text": "alice backup",
            },
        }

        EVENT = parse_command(UPDATE, "alice", "12345")

        self.assertIsNotNone(EVENT)
        self.assertEqual(EVENT.command, "backup")
        self.assertEqual(EVENT.args, "")

# --------------------------------------------------------------------------
# This test confirms auth commands preserve argument payload, such as
# MFA codes.
# --------------------------------------------------------------------------
    def test_parse_auth_command_with_arg(self) -> None:
        UPDATE = {
            "update_id": 102,
            "message": {
                "chat": {"id": 12345},
                "text": "alice auth 123456",
            },
        }

        EVENT = parse_command(UPDATE, "alice", "12345")

        self.assertIsNotNone(EVENT)
        self.assertEqual(EVENT.command, "auth")
        self.assertEqual(EVENT.args, "123456")

# --------------------------------------------------------------------------
# This test confirms messages from unexpected chats are ignored for safety.
# --------------------------------------------------------------------------
    def test_ignore_wrong_chat(self) -> None:
        UPDATE = {
            "update_id": 103,
            "message": {
                "chat": {"id": 67890},
                "text": "alice backup",
            },
        }

        EVENT = parse_command(UPDATE, "alice", "12345")

        self.assertIsNone(EVENT)

# --------------------------------------------------------------------------
# This test confirms commands are ignored when no chat ID is configured.
# --------------------------------------------------------------------------
    def test_ignore_commands_when_expected_chat_is_not_configured(self) -> None:
        UPDATE = {
            "update_id": 103,
            "message": {
                "chat": {"id": 12345},
                "text": "alice backup",
            },
        }

        EVENT = parse_command(UPDATE, "alice", "")

        self.assertIsNone(EVENT)

# --------------------------------------------------------------------------
# This test confirms messages without the username prefix are not
# treated as commands.
# --------------------------------------------------------------------------
    def test_ignore_without_prefix(self) -> None:
        UPDATE = {
            "update_id": 104,
            "message": {
                "chat": {"id": 12345},
                "text": "backup",
            },
        }

        EVENT = parse_command(UPDATE, "alice", "12345")

        self.assertIsNone(EVENT)


# ------------------------------------------------------------------------------
# These tests cover endpoint and API request helper behaviour.
# ------------------------------------------------------------------------------
class TestTelegramApiHelpers(unittest.TestCase):
# --------------------------------------------------------------------------
# This test confirms endpoint generation follows Bot API URL format.
# --------------------------------------------------------------------------
    def test_get_endpoint(self) -> None:
        ENDPOINT = get_endpoint("abc123", "sendMessage")
        self.assertEqual(ENDPOINT, "https://api.telegram.org/botabc123/sendMessage")

# --------------------------------------------------------------------------
# This test confirms send_message returns False without token or chat ID.
# --------------------------------------------------------------------------
    def test_send_message_requires_token_and_chat_id(self) -> None:
        self.assertFalse(telegram_bot.send_message(TelegramConfig("", "12345"), "hello"))
        self.assertFalse(telegram_bot.send_message(TelegramConfig("token", ""), "hello"))

# --------------------------------------------------------------------------
# This test confirms successful send_message returns True.
# --------------------------------------------------------------------------
    def test_send_message_success(self) -> None:
        CONFIG = TelegramConfig("token", "12345")
        RESPONSE = Mock(ok=True)
        RESPONSE.json.return_value = {"ok": True}

        with patch("app.telegram_bot.requests.post", return_value=RESPONSE) as POST:
            RESULT = telegram_bot.send_message(CONFIG, "hello", TIMEOUT=10)

        self.assertTrue(RESULT)
        POST.assert_called_once_with(
            "https://api.telegram.org/bottoken/sendMessage",
            json={"chat_id": "12345", "text": "hello"},
            timeout=10,
        )

# --------------------------------------------------------------------------
# This test confirms send_message_result returns success with no failure
# detail for an accepted Telegram API request.
# --------------------------------------------------------------------------
    def test_send_message_result_success(self) -> None:
        CONFIG = TelegramConfig("token", "12345")
        RESPONSE = Mock(ok=True)
        RESPONSE.json.return_value = {"ok": True}

        with patch("app.telegram_bot.requests.post", return_value=RESPONSE):
            RESULT = send_message_result(CONFIG, "hello")

        self.assertTrue(RESULT.success)
        self.assertFalse(RESULT.disabled)
        self.assertEqual(RESULT.failure_detail, "")

# --------------------------------------------------------------------------
# This test confirms missing Telegram config is treated as disabled
# integration rather than a delivery failure.
# --------------------------------------------------------------------------
    def test_send_message_result_marks_missing_config_as_disabled(self) -> None:
        RESULT = send_message_result(TelegramConfig("", "12345"), "hello")
        self.assertFalse(RESULT.success)
        self.assertTrue(RESULT.disabled)
        self.assertIn("not configured", RESULT.failure_detail)

# --------------------------------------------------------------------------
# This test confirms update polling is disabled when the chat ID is missing.
# --------------------------------------------------------------------------
    def test_fetch_updates_returns_empty_when_chat_id_is_missing(self) -> None:
        with patch("app.telegram_bot.requests.get") as GET:
            RESULT = telegram_bot.fetch_updates(TelegramConfig("token", ""), None)

        self.assertEqual(RESULT, [])
        GET.assert_not_called()

# --------------------------------------------------------------------------
# This test confirms send_message returns False when Telegram rejects the
# request in a JSON payload despite HTTP success.
# --------------------------------------------------------------------------
    def test_send_message_rejects_http_ok_with_api_failure(self) -> None:
        CONFIG = TelegramConfig("token", "12345")
        RESPONSE = Mock(ok=True)
        RESPONSE.json.return_value = {"ok": False, "description": "Bad Request"}

        with patch("app.telegram_bot.requests.post", return_value=RESPONSE):
            RESULT = telegram_bot.send_message(CONFIG, "hello")

        self.assertFalse(RESULT)

# --------------------------------------------------------------------------
# This test confirms send_message_result exposes Telegram API failure detail.
# --------------------------------------------------------------------------
    def test_send_message_result_returns_api_failure_detail(self) -> None:
        CONFIG = TelegramConfig("token", "12345")
        RESPONSE = Mock(ok=True)
        RESPONSE.json.return_value = {
            "ok": False,
            "description": "Bad Request: unsupported characters",
        }

        with patch("app.telegram_bot.requests.post", return_value=RESPONSE):
            RESULT = send_message_result(CONFIG, "hello")

        self.assertFalse(RESULT.success)
        self.assertFalse(RESULT.disabled)
        self.assertIn("Bad Request", RESULT.failure_detail)

# --------------------------------------------------------------------------
# This test confirms request exceptions in send_message return False.
# --------------------------------------------------------------------------
    def test_send_message_request_exception(self) -> None:
        CONFIG = TelegramConfig("token", "12345")

        with patch(
            "app.telegram_bot.requests.post",
            side_effect=telegram_bot.requests.RequestException("boom"),
        ):
            RESULT = telegram_bot.send_message(CONFIG, "hello")

        self.assertFalse(RESULT)

# --------------------------------------------------------------------------
# This test confirms send_message_result exposes transport failure detail.
# --------------------------------------------------------------------------
    def test_send_message_result_returns_request_failure_detail(self) -> None:
        CONFIG = TelegramConfig("token", "12345")

        with patch(
            "app.telegram_bot.requests.post",
            side_effect=telegram_bot.requests.RequestException("boom"),
        ):
            RESULT = send_message_result(CONFIG, "hello")

        self.assertFalse(RESULT.success)
        self.assertFalse(RESULT.disabled)
        self.assertIn("Telegram request failed", RESULT.failure_detail)
        self.assertIn("boom", RESULT.failure_detail)

# --------------------------------------------------------------------------
# "requests.RequestException" commonly stringifies to include the failed
# request's full URL, and Telegram endpoint URLs embed the bot token
# directly. This regression test covers that behaviour boundary, so a
# transport failure during "send_message_result" cannot leak the bot
# token into "failure_detail", which worker logging writes verbatim.
# --------------------------------------------------------------------------
    def test_send_message_result_redacts_token_from_request_exception(
        self,
    ) -> None:
        TOKEN = "123456:real-bot-token"
        CONFIG = TelegramConfig(TOKEN, "12345")
        URL = get_endpoint(TOKEN, "sendMessage")

        with patch(
            "app.telegram_bot.requests.post",
            side_effect=telegram_bot.requests.RequestException(
                f"SSLError fetching {URL}"
            ),
        ):
            RESULT = send_message_result(CONFIG, "hello")

        self.assertFalse(RESULT.success)
        self.assertNotIn(TOKEN, RESULT.failure_detail)
        self.assertIn("<redacted-bot-token>", RESULT.failure_detail)

# --------------------------------------------------------------------------
# This test confirms redact_token replaces every occurrence of the token.
# --------------------------------------------------------------------------
    def test_redact_token_removes_token_from_text(self) -> None:
        RESULT = redact_token("secret", "a secret and another secret")
        self.assertNotIn("secret", RESULT)
        self.assertEqual(RESULT.count("<redacted-bot-token>"), 2)

# --------------------------------------------------------------------------
# This test confirms redact_token is a no-op when no token is configured,
# so it never raises on an empty replacement target.
# --------------------------------------------------------------------------
    def test_redact_token_handles_empty_token(self) -> None:
        RESULT = redact_token("", "unchanged text")
        self.assertEqual(RESULT, "unchanged text")

# --------------------------------------------------------------------------
# This test confirms fetch_updates returns empty when token is missing.
# --------------------------------------------------------------------------
    def test_fetch_updates_requires_token(self) -> None:
        RESULT = telegram_bot.fetch_updates(TelegramConfig("", "12345"), OFFSET=None)
        self.assertEqual(RESULT, [])

# --------------------------------------------------------------------------
# This test confirms successful fetch_updates returns Telegram result list.
# --------------------------------------------------------------------------
    def test_fetch_updates_success(self) -> None:
        CONFIG = TelegramConfig("token", "12345")
        RESPONSE = Mock(ok=True)
        RESPONSE.json.return_value = {"ok": True, "result": [{"update_id": 1}]}

        with patch("app.telegram_bot.requests.get", return_value=RESPONSE) as GET:
            RESULT = telegram_bot.fetch_updates(CONFIG, OFFSET=11, TIMEOUT=7)

        self.assertEqual(RESULT, [{"update_id": 1}])
        GET.assert_called_once_with(
            "https://api.telegram.org/bottoken/getUpdates",
            params={"timeout": 7, "offset": 11},
            timeout=12,
        )

# --------------------------------------------------------------------------
# This test confirms fetch_updates handles API and payload failure states.
# --------------------------------------------------------------------------
    def test_fetch_updates_handles_non_ok_and_bad_payload(self) -> None:
        CONFIG = TelegramConfig("token", "12345")
        RESPONSE = Mock(ok=False)

        with patch("app.telegram_bot.requests.get", return_value=RESPONSE):
            self.assertEqual(telegram_bot.fetch_updates(CONFIG, OFFSET=None), [])

        RESPONSE.ok = True
        RESPONSE.json.return_value = {"ok": False}

        with patch("app.telegram_bot.requests.get", return_value=RESPONSE):
            self.assertEqual(telegram_bot.fetch_updates(CONFIG, OFFSET=None), [])

        RESPONSE.json.return_value = {"ok": True, "result": {"bad": "shape"}}

        with patch("app.telegram_bot.requests.get", return_value=RESPONSE):
            self.assertEqual(telegram_bot.fetch_updates(CONFIG, OFFSET=None), [])

        RESPONSE.json.side_effect = ValueError("bad json")

        with patch("app.telegram_bot.requests.get", return_value=RESPONSE):
            self.assertEqual(telegram_bot.fetch_updates(CONFIG, OFFSET=None), [])

# --------------------------------------------------------------------------
# This test confirms request exceptions in fetch_updates return empty list.
# --------------------------------------------------------------------------
    def test_fetch_updates_request_exception(self) -> None:
        CONFIG = TelegramConfig("token", "12345")

        with patch(
            "app.telegram_bot.requests.get",
            side_effect=telegram_bot.requests.RequestException("boom"),
        ):
            RESULT = telegram_bot.fetch_updates(CONFIG, OFFSET=None)

        self.assertEqual(RESULT, [])

# --------------------------------------------------------------------------
# This test confirms fetch_updates emits debug diagnostics for disabled
# polling, transport failures, and successful empty polls.
# --------------------------------------------------------------------------
    def test_fetch_updates_emits_debug_diagnostics(self) -> None:
        LOG_LINE = Mock()
        LOG_FILE = Path("/tmp/worker.log")
        CONFIG = TelegramConfig("token", "12345")
        RESPONSE = Mock(ok=True)
        RESPONSE.json.return_value = {"ok": True, "result": []}

        with patch("app.telegram_bot.requests.get", return_value=RESPONSE):
            RESULT = telegram_bot.fetch_updates(
                CONFIG,
                OFFSET=17,
                LOG_LINE_FN=LOG_LINE,
                LOG_FILE=LOG_FILE,
            )

        self.assertEqual(RESULT, [])
        DEBUG_LINES = [
            CALL.args[2]
            for CALL in LOG_LINE.call_args_list
            if CALL.args[1] == "debug"
        ]
        self.assertTrue(
            any("Telegram update poll started:" in LINE for LINE in DEBUG_LINES)
        )
        self.assertTrue(
            any("Telegram update poll completed: updates=0." in LINE for LINE in DEBUG_LINES)
        )

        LOG_LINE.reset_mock()

        with patch(
            "app.telegram_bot.requests.get",
            side_effect=telegram_bot.requests.RequestException("boom"),
        ):
            RESULT = telegram_bot.fetch_updates(
                CONFIG,
                OFFSET=None,
                LOG_LINE_FN=LOG_LINE,
                LOG_FILE=LOG_FILE,
            )

        self.assertEqual(RESULT, [])
        DEBUG_LINES = [
            CALL.args[2]
            for CALL in LOG_LINE.call_args_list
            if CALL.args[1] == "debug"
        ]
        self.assertTrue(
            any("reason=request_exception" in LINE for LINE in DEBUG_LINES)
        )
        self.assertFalse(any("boom" in LINE for LINE in DEBUG_LINES))

        LOG_LINE.reset_mock()
        RESULT = telegram_bot.fetch_updates(
            TelegramConfig("", "12345"),
            OFFSET=None,
            LOG_LINE_FN=LOG_LINE,
            LOG_FILE=LOG_FILE,
        )

        self.assertEqual(RESULT, [])
        DEBUG_LINES = [
            CALL.args[2]
            for CALL in LOG_LINE.call_args_list
            if CALL.args[1] == "debug"
        ]
        self.assertTrue(
            any("reason=bot_token_missing" in LINE for LINE in DEBUG_LINES)
        )


# ------------------------------------------------------------------------------
# These tests cover extra command parsing edge conditions.
# ------------------------------------------------------------------------------
class TestTelegramParseCommandEdges(unittest.TestCase):
# --------------------------------------------------------------------------
# This test confirms updates without message payload are ignored.
# --------------------------------------------------------------------------
    def test_parse_command_ignores_non_message_update(self) -> None:
        EVENT = parse_command({"update_id": 5}, "alice", "12345")
        self.assertIsNone(EVENT)

# --------------------------------------------------------------------------
# This test confirms unknown commands are ignored.
# --------------------------------------------------------------------------
    def test_parse_command_ignores_unknown_command(self) -> None:
        UPDATE = {
            "update_id": 6,
            "message": {"chat": {"id": 12345}, "text": "alice ping"},
        }
        EVENT = parse_command(UPDATE, "alice", "12345")
        self.assertIsNone(EVENT)

# --------------------------------------------------------------------------
# This test confirms command matching is case-insensitive on username.
# --------------------------------------------------------------------------
    def test_parse_command_allows_case_insensitive_prefix(self) -> None:
        UPDATE = {
            "update_id": 7,
            "message": {"chat": {"id": 12345}, "text": "Alice ReAuth 123456"},
        }
        EVENT = parse_command(UPDATE, "alice", "12345")
        self.assertIsNotNone(EVENT)
        self.assertEqual(EVENT.command, "reauth")
        self.assertEqual(EVENT.args, "123456")


# ------------------------------------------------------------------------------
# These tests cover Telegram response validation behaviour.
# ------------------------------------------------------------------------------
class TestTelegramResponseValidation(unittest.TestCase):
# --------------------------------------------------------------------------
# This test confirms HTTP success alone is not treated as Telegram API success.
# --------------------------------------------------------------------------
    def test_response_is_ok_requires_json_ok(self) -> None:
        RESPONSE = Mock(ok=True)
        RESPONSE.json.return_value = {"ok": False}
        self.assertFalse(response_is_ok(RESPONSE))

# --------------------------------------------------------------------------
# This test confirms malformed JSON is treated as an API failure.
# --------------------------------------------------------------------------
    def test_response_is_ok_rejects_invalid_json(self) -> None:
        RESPONSE = Mock(ok=True)
        RESPONSE.json.side_effect = ValueError("bad json")
        self.assertFalse(response_is_ok(RESPONSE))


if __name__ == "__main__":
    unittest.main()
