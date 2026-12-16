"""Offline protocol, size and isolation checks for one paid image operation."""

from __future__ import annotations

import base64
import json
import sys
import unittest
from email import policy
from email.parser import BytesParser
from pathlib import Path
from unittest.mock import patch

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from novelkit import cover_images as images

# Decoding / dimension checks on the actual image are done in the cover service.
KEY = "fixture-credential"
PROMPT = "雾港边的灯塔，封面参考图 1"
IMAGE = b"cover-bytes"
B64 = base64.b64encode(IMAGE).decode()
REFS = [
    ("image/jpeg", b"genre"),
    ("image/png", b"subject"),
    ("image/webp", b"previous"),
]
PARAMS = {
    "api_key": KEY,
    "base_url": "https://gateway.test/v1",
    "protocol": "openai_chat",
    "model": "test-model",
    "prompt": PROMPT,
    "references": [],
}
URL = "https://cdn.test/artwork?sig=example-signature"


def answer(*addresses):
    return [(2, 1, 6, "", (ip, 443)) for ip in addresses]


class CoverImages(unittest.TestCase):
    def setUp(self):
        self.requests = []
        self.replies = [{"data": [{"b64_json": B64}]}]

        def send(request):
            request.read()
            self.requests.append(request)
            reply = self.replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return (
                reply
                if isinstance(reply, httpx.Response)
                else httpx.Response(200, json=reply)
            )

        transport = patch.object(
            httpx.HTTPTransport, "handle_request", side_effect=send
        )
        self.addCleanup(transport.stop)
        transport.start()
        resolver = patch.object(
            images.socket, "getaddrinfo", return_value=answer("1.1.1.1")
        )
        self.addCleanup(resolver.stop)
        self.resolve = resolver.start()

    def run_request(self, **kwargs):
        self.assertEqual(images.generate(**{**PARAMS, **kwargs}), IMAGE)
        request = self.requests[0]
        self.assertEqual(request.method, "POST")
        self.assertEqual(request.headers["Authorization"], "Bearer " + KEY)
        return request

    def test_auto_uses_images_generation_without_references(self):
        request = self.run_request(base_url=PARAMS["base_url"] + "/chat/completions/")
        self.assertEqual(request.url.path, "/v1/images/generations")
        self.assertEqual(
            json.loads(request.content),
            {"model": "test-model", "prompt": PROMPT, "n": 1, "size": "1024x1536"},
        )
        self.assertEqual(len(self.requests), 1)

    def test_edits_use_ordered_multipart_and_keep_prompt(self):
        for refs in (REFS, REFS[:1]):
            self.requests.clear()
            self.replies = [{"data": [{"b64_json": B64}]}]
            request = self.run_request(mode="images", references=refs)
            self.assertEqual(request.url.path, "/v1/images/edits")
            header = (
                b"Content-Type: "
                + request.headers["content-type"].encode()
                + b"\r\n\r\n"
            )
            parts = BytesParser(policy=policy.default).parsebytes(
                header + request.content
            )
            ordered = []
            for part in parts.iter_parts():
                field = part.get_param("name", header="content-disposition")
                if part.get_filename():
                    self.assertEqual(field, "image[]" if len(refs) > 1 else "image")
                    ordered.append(
                        (part.get_content_type(), part.get_payload(decode=True))
                    )
                elif field == "prompt":
                    self.assertEqual(part.get_payload(decode=True).decode(), PROMPT)
            self.assertEqual(ordered, refs)

    def test_chat_image_output_and_ordered_inline_references(self):
        url = "data:image/png;base64," + B64
        self.replies = [
            {"choices": [{"message": {"images": [{"image_url": {"url": url}}]}}]}
        ]
        req = self.run_request(mode="chat", references=REFS)
        self.assertEqual(req.url.path, "/v1/chat/completions")
        obj = json.loads(req.content)
        self.assertIn("image", obj["modalities"])
        parts = obj["messages"][0]["content"]
        self.assertEqual(parts[0], {"type": "text", "text": PROMPT})
        self.assertEqual(
            [part["image_url"]["url"] for part in parts[1:]],
            [
                f"data:{mime};base64," + base64.b64encode(blob).decode()
                for mime, blob in REFS
            ],
        )

    def test_openrouter_dedicated_images_endpoint(self):
        req = self.run_request(base_url="https://openrouter.ai/api/v1", references=REFS)
        self.assertEqual(req.url.path, "/api/v1/images")
        refs = json.loads(req.content)["input_references"]
        self.assertTrue(
            refs[0]["image_url"]["url"].startswith("data:image/jpeg;base64,")
        )

    def test_responses_uses_selected_driver_and_one_image_tool(self):
        self.replies = [
            {
                "output": [
                    {"type": "message", "result": "ignore"},
                    {"type": "image_generation_call", "result": B64},
                ]
            }
        ]
        req = self.run_request(protocol="openai_responses", references=REFS)
        self.assertEqual(req.url.path, "/v1/responses")
        obj = json.loads(req.content)
        self.assertEqual(obj["model"], PARAMS["model"])
        self.assertEqual(obj["tools"][0]["type"], "image_generation")
        self.assertFalse(obj["store"])
        self.assertFalse(obj["parallel_tool_calls"])
        self.assertEqual(
            [c["type"] for c in obj["input"][0]["content"]],
            ["input_text", "input_image", "input_image", "input_image"],
        )

    def test_dashscope_keeps_workspace_host_and_maps_native_parts(self):
        self.replies = [
            {
                "output": {
                    "choices": [
                        {
                            "message": {
                                "content": [{"image": "data:image/png;base64," + B64}]
                            }
                        }
                    ]
                }
            }
        ]
        req = self.run_request(
            protocol="dashscope",
            base_url="https://workspace.test/compatible-mode/v1",
            references=REFS,
            model="qwen-image-2.0-pro",
        )
        self.assertEqual(
            str(req.url),
            "https://workspace.test/api/v1/services/aigc/multimodal-generation/generation",
        )
        content = json.loads(req.content)["input"]["messages"][0]["content"]
        self.assertEqual(content[-1], {"text": PROMPT})
        self.assertEqual(len(content), 4)

    def test_reject_unsupported_locally(self):
        for change in (
            {"protocol": "anthropic_messages"},
            {"mode": "bad"},
            {"references": [("text/html", b"bad")]},
            {
                "protocol": "dashscope",
                "model": "qwen-image-2.0",
                "references": REFS * 2,
            },
        ):
            with self.assertRaises(images.Error):
                images.generate(**{**PARAMS, **change})
        self.assertFalse(self.requests)

    def test_download_pins_a_validated_address_without_forwarding_secrets(self):
        self.replies = [{"data": [{"url": URL}]}, httpx.Response(200, content=IMAGE)]
        self.run_request()
        self.resolve.assert_called_once()
        self.assertEqual(len(self.requests), 2)
        get = self.requests[1]
        self.assertEqual(get.method, "GET")
        self.assertEqual(get.url.host, "1.1.1.1")
        self.assertEqual(get.url.query, b"sig=example-signature")
        self.assertEqual(get.headers["host"], "cdn.test")
        self.assertEqual(get.extensions["sni_hostname"], "cdn.test")
        self.assertLessEqual(get.extensions["timeout"]["read"], 30)
        self.assertNotIn("authorization", get.headers)
        self.assertNotIn("cookie", get.headers)

    def test_download_refuses_bad_schemes_userinfo_rebinding_and_private_addresses(
        self,
    ):
        for url in (
            "http://cdn.test/image",
            "https://u:p@cdn.test/",
            "https://cdn.test:444/",
            "file:///test",
            URL + KEY,
            "https://user.local/",
            "https://[fe80::1%25eth0]/",
        ):
            with self.subTest(url=url), self.assertRaises(images.Error):
                images._download(url, KEY)
        self.resolve.assert_not_called()
        for ip in (
            "127.0.0.1",
            "::1",
            "169.254.169.254",
            "10.8.0.1",
            "100.64.0.1",
            "224.0.0.1",
            "::ffff:192.168.1.1",
            "64:ff9b::7f00:1",
            "2002:7f00:1::",
        ):
            self.resolve.return_value = answer("1.1.1.1", ip)
            with self.subTest(ip=ip), self.assertRaises(images.Error):
                images._download(URL, KEY)
        self.assertFalse(self.requests)

    def test_never_follow_image_redirect(self):
        self.replies = [
            {"data": [{"url": URL}]},
            httpx.Response(302, headers={"Location": "https://cdn.test/image2"}),
        ]
        with self.assertRaises(images.Error):
            images.generate(**PARAMS)
        self.assertEqual([r.method for r in self.requests], ["POST", "GET"])

    def test_size_checks_cover_declared_length_stream_and_base64_padding(self):
        with patch.object(images, "MAX_IMAGE", 4):
            for reply in (
                httpx.Response(200, headers={"Content-Length": "5"}),
                httpx.Response(200, content=iter([b"abc", b"de"])),
            ):
                self.replies = [reply]
                with self.assertRaisesRegex(images.Error, "过大"):
                    images._download(URL, KEY)
            for blob in (b"12345", b"123456789"):
                self.replies = [
                    {"data": [{"b64_json": base64.b64encode(blob).decode()}]}
                ]
                with self.assertRaisesRegex(images.Error, "过大"):
                    images.generate(**PARAMS)
            self.replies = [httpx.Response(200, headers={"Content-Length": "99999999"})]
            with self.assertRaisesRegex(images.Error, "过大"):
                images.generate(**PARAMS)

    def test_errors_do_not_retry_or_expose_provider_details(self):
        private = "provider details " + PROMPT + KEY
        for reply in (
            httpx.Response(503, text=private),
            httpx.Response(302, headers={"location": URL}),
            httpx.ReadTimeout(private),
            {"error": private},
            {"data": [{"b64_json": private}]},
            {"choices": [{"message": {"content": "![unexpected](" + URL + ")"}}]},
        ):
            self.requests.clear()
            self.replies = [reply]
            with self.assertRaises(images.Error) as error:
                images.generate(**PARAMS)
            for value in (KEY, PROMPT, "provider details"):
                self.assertNotIn(value, str(error.exception))
            self.assertEqual(len(self.requests), 1)
        self.resolve.assert_not_called()


if __name__ == "__main__":
    unittest.main()
