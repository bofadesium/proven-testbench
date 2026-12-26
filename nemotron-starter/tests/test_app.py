"""Runs the whole app against a fake Token Factory. Needs no key or network.

    python -m unittest discover tests
"""
import base64
import io
import json
import os
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import nemotron
from app import app
from PIL import Image

PRICES = [14.50, 4.25, 6.80, 1.95, 3.75]
received = []
always_call_tool = False
status = 200


class FakeTokenFactory(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        received.append({"path": self.path, "auth": self.headers["Authorization"], "body": body})
        if body["messages"][-1]["role"] == "tool" and not always_call_tool:
            total = json.loads(body["messages"][-1]["content"])["sum"]
            message = {"role": "assistant", "content": f"No. The items add up to {total}."}
            reason = "stop"
        else:
            call = {
                "id": "call_1",
                "type": "function",
                "function": {"name": "add_numbers", "arguments": json.dumps({"numbers": PRICES})},
            }
            message = {"role": "assistant", "content": None, "tool_calls": [call]}
            reason = "tool_calls"
        reply = {
            "id": "x", "object": "chat.completion", "created": 0, "model": body["model"],
            "choices": [{"index": 0, "message": message, "finish_reason": reason}],
            "usage": {"prompt_tokens": 1000, "completion_tokens": 100, "total_tokens": 1100},
        }
        payload = json.dumps(reply if status == 200 else {"error": {"message": "nope"}}).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *_):
        pass


class AppTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), FakeTokenFactory)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        nemotron.BASE_URL = f"http://127.0.0.1:{cls.server.server_port}/v1/"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        global always_call_tool, status
        always_call_tool, status = False, 200
        received.clear()
        os.environ["NEBIUS_API_KEY"] = "test-key"
        self.receipt = (ROOT / "samples" / "receipt.png").read_bytes()

    def ask(self, data, **fields):
        form = {"question": "Does it add up?", "file": (io.BytesIO(data), "upload"), **fields}
        return app.test_client().post("/ask", data=form)

    def test_image_question_with_tool_call(self):
        response = self.ask(self.receipt, thinking="on")
        self.assertEqual(response.status_code, 200)
        self.assertIn("31.25", response.json["answer"])
        self.assertEqual(response.json["tool_calls"][0]["result"], {"sum": "31.25"})
        self.assertAlmostEqual(response.json["cost_usd"], (2000 * 0.30 + 200 * 0.90) / 1e6)

        self.assertEqual(len(received), 2)
        first, second = received[0], received[1]["body"]
        self.assertEqual(first["path"], "/v1/chat/completions")
        self.assertEqual(first["auth"], "Bearer test-key")
        self.assertEqual(first["body"]["model"], "nvidia/Nemotron-3.5-Super-VL")
        self.assertNotIn("chat_template_kwargs", first["body"])
        url = first["body"]["messages"][1]["content"][1]["image_url"]["url"]
        prefix, encoded = url.split(",")
        self.assertEqual(prefix, "data:image/jpeg;base64")
        image = Image.open(io.BytesIO(base64.b64decode(encoded)))
        self.assertLessEqual(max(image.size), nemotron.MAX_IMAGE_SIDE)
        self.assertEqual(second["messages"][-1]["tool_call_id"], "call_1")

    def test_thinking_off(self):
        self.ask(self.receipt)
        self.assertEqual(received[0]["body"]["chat_template_kwargs"], {"enable_thinking": False})

    def test_pdf_pages(self):
        pdf = io.BytesIO()
        Image.new("RGB", (300, 400), "white").save(pdf, "PDF")
        self.assertEqual(self.ask(pdf.getvalue()).status_code, 200)
        response = self.ask(pdf.getvalue(), page="2")
        self.assertEqual(response.status_code, 400)
        self.assertIn("1 page(s)", response.json["error"])

    def test_problems_are_explained(self):
        global always_call_tool, status
        self.assertIn("not an image", self.ask(b"hello").json["error"])
        always_call_tool = True
        self.assertIn("still asking", self.ask(self.receipt).json["error"])
        status = 401
        self.assertIn("rejected the API key", self.ask(self.receipt).json["error"])
        status = 400
        self.assertIn("error 400", self.ask(self.receipt).json["error"])
        del os.environ["NEBIUS_API_KEY"]
        self.assertIn("NEBIUS_API_KEY is not set", self.ask(self.receipt).json["error"])

    def test_run_chat_works_without_images_or_tools(self):
        messages = [{"role": "tool", "tool_call_id": "x", "content": '{"sum": "7"}'}]
        self.assertIn("7", nemotron.run_chat(messages)["answer"])
        self.assertNotIn("tools", received[0]["body"])

    def test_bad_tool_arguments_go_back_to_the_model(self):
        self.assertIn("error", nemotron.run_tool(nemotron.TOOL_FUNCTIONS, "add_numbers", "{not json"))
        self.assertIn("error", nemotron.run_tool(nemotron.TOOL_FUNCTIONS, "unknown", "{}"))


if __name__ == "__main__":
    unittest.main()
