"""No untrusted provider text may escape via summary diagnostics."""

from __future__ import annotations

import asyncio
import json
import sys
import traceback
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from novelkit import agy_subscription, codex_subscription, llm, subscriptions
from novelkit.summary_reply import InvalidReply, classify_exception, parse, validate

SECRET = "机密书稿与密钥"
FINAL = {"summary": ' 甲说："{}"。 ', "brief": "月下的塔"}
BODY = json.dumps(FINAL, ensure_ascii=False)


def reply(content=BODY, reason="stop", **fields):
    message = SimpleNamespace(content=content, **fields)
    return SimpleNamespace(
        choices=[SimpleNamespace(finish_reason=reason, message=message)]
    )


class SummaryReplyTests(unittest.TestCase):
    def check_invalid(self, response, part, retryable=False):
        try:
            parse(response, final=True)
        except InvalidReply as exc:
            self.assertIn(part, str(exc))
            self.assertEqual(exc.retryable, retryable)
            self.assertNotIn(SECRET, traceback.format_exc())
        else:
            self.fail("invalid summary accepted")

    def test_single_wrapped_object_preserves_text(self):
        for content in (
            BODY,
            "\ufeff以下是摘要：\n" + BODY + "\n完毕。",
            "```\n" + BODY + "\n```",
            "回复如下\n```JSON\n" + BODY + "\n```\n以上。",
        ):
            with self.subTest(content=content):
                self.assertEqual(
                    parse(reply(content), True),
                    {"summary": FINAL["summary"].strip(), "brief": FINAL["brief"]},
                )
        self.assertEqual(validate(FINAL, False), {"summary": FINAL["summary"].strip()})

    def test_malformed_or_ambiguous_objects_never_salvaged(self):
        for content in (
            "[" + BODY + "]",
            '{"missing":' + BODY,
            '{"missing":' + BODY + "}",
            BODY + BODY,
            BODY + "{",
            '{"summary":"隐去的字段",' + BODY[1:],
            "```json\n" + BODY,
            '{"error": "' + SECRET + '", "result":' + BODY + "}",
            SECRET * 100 + BODY,
            '{"summary": "' + SECRET + '",}',
            '{"summary":' + "[" * 2000 + "]" * 2000 + "}",
        ):
            with self.assertRaises(InvalidReply):
                parse(reply(content), True)

    def test_correctable_replies_have_actionable_static_reasons(self):
        for raw, part in [
            (reply("", reason="length"), "length"),
            (reply(None), "空回复"),
            (reply("  "), "空回复"),
            (reply([]), "文本"),
            (SimpleNamespace(choices=[]), "空回复"),
            (reply(SECRET + "{"), "JSON"),
            (reply(SECRET * 5000), "32768"),
            (reply('{"summary":"中文"}'), "缺少 brief"),
            (reply('{"unrelated":"' + SECRET + '"}'), "缺少 summary"),
        ]:
            self.check_invalid(raw, part, True)
        for value, part in [
            (SECRET + "\u0001", "非法字符"),
            (SECRET + "\udfff", "非法字符"),
            ("英" * 4097, "4096"),
            ("English only", "不含中文"),
            ("", "为空"),
            ([SECRET], "字符串"),
        ]:
            self.check_invalid(reply(json.dumps(dict(FINAL, brief=value))), part, True)

    def test_explicit_rejection_overrides_valid_content(self):
        self.check_invalid(reply(reason="content_filter"), "content_filter")
        self.check_invalid(reply(refusal=SECRET), "refusal")
        self.check_invalid(reply(reason=SECRET), "finish_reason")
        response = reply()
        response.error = SECRET
        self.check_invalid(response, "错误")
        for field in ({"error": SECRET}, {"refusal": SECRET}, {"success": False}):
            self.check_invalid(
                reply(json.dumps({**FINAL, **field})),
                "refusal" if "refusal" in field else "错误",
            )

    def test_responses_adapter_preserves_stop_reasons(self):
        refused = [{"content": [{"type": "refusal", "refusal": SECRET}]}]
        for raw, reason in [
            ({"incomplete_details": {"reason": "content_filter"}}, "content_filter"),
            ({"incomplete_details": {"reason": "max_output_tokens"}}, "length"),
            ({"status": "failed", "error": SECRET}, "错误"),
            ({"status": "in_progress"}, "finish_reason"),
            ({"output": refused}, "refusal"),
        ]:
            result = llm._parse_responses_body({"output_text": BODY, **raw})
            self.check_invalid(result, reason, reason == "length")
        result = llm._parse_responses_body(
            {
                "output_text": BODY,
                "output": [{"content": [{"type": "output_text", "text": BODY}]}],
            }
        )
        self.assertEqual(parse(result, True)["brief"], FINAL["brief"])

    def test_anthropic_adapter_preserves_stop_reasons(self):
        for stop, part in (
            ("max_tokens", "length"),
            ("refusal", "refusal"),
            ("pause_turn", "finish_reason"),
            ("model_context_window_exceeded", "上下文"),
        ):
            result = llm._parse_anthropic_body(
                {"content": [{"type": "text", "text": BODY}], "stop_reason": stop}
            )
            self.check_invalid(result, part, stop == "max_tokens")

    def test_exception_classification_never_echoes_input(self):
        for exc, part, retry in (
            (llm.ProtocolHTTPError(401, SECRET), "401", False),
            (llm.ProtocolHTTPError(429, SECRET), "限流", False),
            (llm.ProtocolHTTPError(503, SECRET), "503", False),
            (llm.ResponseParseError(SECRET, raw=SECRET), "JSON", True),
            (json.JSONDecodeError(SECRET, SECRET, 0), "JSON", True),
            (subscriptions.EmptyResponse(SECRET), "空回复", True),
            (subscriptions.Error(SECRET), "订阅", False),
            (TimeoutError(SECRET), "超时", False),
            (ConnectionError(SECRET), "连接", False),
            (ValueError(SECRET), "失败", False),
        ):
            failure = classify_exception(exc)
            self.assertNotIn(SECRET, str(failure))
            self.assertIn(part, str(failure))
            self.assertEqual(failure.retryable, retry)

    def test_agy_distinguishes_blank_text_from_cli_failures(self):
        with (
            patch.object(
                agy_subscription, "run_prompt", return_value={"response": "  "}
            ),
            self.assertRaises(subscriptions.EmptyResponse),
        ):
            agy_subscription.complete(model="test", prompt=SECRET, timeout=1)
        with patch.object(agy_subscription, "run_prompt", return_value={}):
            with self.assertRaises(subscriptions.Error) as caught:
                agy_subscription.complete(model="test", prompt=SECRET, timeout=1)
            self.assertFalse(classify_exception(caught.exception).retryable)

    def test_codex_retries_only_blank_completed_text(self):
        server = codex_subscription._Server(None, False)
        started = {
            "modelProvider": "openai",
            "model": "test",
            "approvalPolicy": "never",
            "cwd": ".",
            "thread": {"id": "t", "ephemeral": True},
            "sandbox": {"type": "readOnly", "networkAccess": False},
        }
        for items, retry in (
            ([], False),
            ([{"type": "agentMessage", "text": " "}], True),
        ):
            server.request = AsyncMock(
                side_effect=[{}, started, {"turn": {"id": "turn"}}]
            )
            server.completed = AsyncMock(return_value=items)
            with self.assertRaises(subscriptions.Error) as caught:
                asyncio.run(server.turn(".", {}, "test", SECRET, [], False, None))
            self.assertEqual(classify_exception(caught.exception).retryable, retry)


if __name__ == "__main__":
    unittest.main()
