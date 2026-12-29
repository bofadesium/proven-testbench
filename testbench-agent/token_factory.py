"""Calls NVIDIA Nemotron 3.5 Super VL on Nebius Token Factory."""
import base64
import io
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI
from PIL import Image

from rules import RuleError

load_dotenv()  # reads a local .env file if there is one

MODEL = os.environ.get("NEBIUS_MODEL", "nvidia/Nemotron-3.5-Super-VL")
BASE_URL = os.environ.get("NEBIUS_BASE_URL", "https://api.tokenfactory.nebius.com/v1/")
PRICE_INPUT, PRICE_CACHED, PRICE_OUTPUT = 0.30, 0.06, 0.90  # US dollars per million tokens, on 2026-12-26
MAX_OUTPUT_TOKENS = 32768  # the model's reasoning and its answer share this
PICTURE_WIDTH = 1800  # pixels, which make about 2,500 tokens


@dataclass
class Reply:
    text: str
    cost: float  # US dollars, estimated from the token counts
    finished: bool  # False if the reply was cut off


def picture(image: Path | Image.Image, width: int = PICTURE_WIDTH) -> dict:
    """An image as a part of a message. Those below this width are enlarged, so that thin marks such as a bar stay visible."""
    image = (image if isinstance(image, Image.Image) else Image.open(image)).convert("RGB")
    scale = width / image.width
    if scale > 1:
        image = image.resize((width, round(image.height * scale)), Image.Resampling.LANCZOS)
    data = io.BytesIO()
    image.save(data, "PNG")
    return {"type": "image_url",
            "image_url": {"url": f"data:image/png;base64,{base64.b64encode(data.getvalue()).decode()}"}}


class Nemotron:
    def __init__(self):
        if "NEBIUS_API_KEY" not in os.environ:
            raise SystemExit("Set NEBIUS_API_KEY, or put it in a file named .env. Get a key at https://tokenfactory.nebius.com")
        self.client = OpenAI(api_key=os.environ["NEBIUS_API_KEY"], base_url=BASE_URL, max_retries=4)
        self.spent = 0.0

    def ask(self, messages: list[dict], effort: str = "medium") -> Reply:
        """The effort is "off", "medium" or "full". With full effort the model often thinks until it has no room left
        for an answer. With "off", an answer takes about 2 seconds."""
        looks = any(isinstance(message["content"], list) for message in messages)
        thinking = {"enable_thinking": effort != "off"} | ({"medium_effort": True} if effort == "medium" else {})
        response = self.client.chat.completions.create(
            model=MODEL, messages=messages, max_tokens=MAX_OUTPUT_TOKENS, extra_body={"chat_template_kwargs": thinking},
            temperature=0.6 if looks else 1.0, top_p=0.95)  # the model card's values for pictures and for text
        usage, choice = response.usage, response.choices[0]
        cached = getattr(usage.prompt_tokens_details, "cached_tokens", None) or 0
        cost = ((usage.prompt_tokens - cached) * PRICE_INPUT + cached * PRICE_CACHED
                + usage.completion_tokens * PRICE_OUTPUT) / 1e6
        self.spent += cost
        return Reply(choice.message.content or "", cost, choice.finish_reason == "stop")


def json_in(text: str) -> dict:
    blocks = re.findall(r"```(?:json)?\s*\n(.*?)```", text, re.S)
    try:
        data = json.loads(blocks[-1] if blocks else text)
    except json.JSONDecodeError as error:
        raise RuleError(f"the answer is not JSON: {error}") from error
    if not isinstance(data, dict):
        raise RuleError("the answer is not a JSON object")
    return data
