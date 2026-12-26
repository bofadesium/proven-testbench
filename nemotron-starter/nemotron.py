"""Everything that talks to Nemotron 3.5 Super VL on Nebius Token Factory."""
import base64
import io
import json
import os
from decimal import Decimal

import pypdfium2 as pdfium
from dotenv import load_dotenv
from openai import OpenAI
from PIL import Image, ImageOps

load_dotenv()  # reads a local .env file if there is one

MODEL = os.environ.get("NEBIUS_MODEL", "nvidia/Nemotron-3.5-Super-VL")
BASE_URL = os.environ.get("NEBIUS_BASE_URL", "https://api.tokenfactory.nebius.com/v1/")

# US dollars per 1 million tokens, from Nebius's model page on 2026-12-26.
PRICE_INPUT = 0.30
PRICE_CACHED_INPUT = 0.06
PRICE_OUTPUT = 0.90

MAX_IMAGE_SIDE = 1600  # pixels; smaller images cost fewer tokens
MAX_OUTPUT_TOKENS = 4096  # the model's reasoning and its answer share this
MAX_ROUNDS = 4  # stops a model that keeps asking for tools

SYSTEM_PROMPT = (
    "Answer questions about the attached image. Use only what you can see in it, "
    "and say so when something is unreadable or missing. "
    "Use the add_numbers tool for any addition instead of adding in your head."
)


class AppError(Exception):
    """A problem with a message that is safe and useful to show the user."""


# --- The tool -----------------------------------------------------------------
# The model never runs code. It asks for a tool by name, we run the function,
# and we send the result back. To add a tool, write a function, describe it in
# TOOLS, and list it in TOOL_FUNCTIONS.

def add_numbers(numbers):
    return {"sum": str(sum((Decimal(str(n)) for n in numbers), Decimal(0)))}


TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "add_numbers",
            "description": "Add a list of numbers exactly, such as the prices on a receipt.",
            "parameters": {
                "type": "object",
                "properties": {
                    "numbers": {"type": "array", "items": {"type": "number"}}
                },
                "required": ["numbers"],
            },
        },
    }
]
TOOL_FUNCTIONS = {"add_numbers": add_numbers}


def run_tool(tool_functions, name, arguments_json):
    """Run one tool. Errors go back to the model so it can correct itself."""
    try:
        return tool_functions[name](**json.loads(arguments_json))
    except Exception as error:
        return {"error": f"{type(error).__name__}: {error}"}


# --- The image ----------------------------------------------------------------

def file_to_data_url(data, page=1):
    """Turn image or PDF bytes into the base64 JPEG that the API accepts."""
    if data.startswith(b"%PDF"):
        try:
            pdf = pdfium.PdfDocument(data)
        except pdfium.PdfiumError as error:
            raise AppError("That PDF could not be opened.") from error
        if not 1 <= page <= len(pdf):
            raise AppError(f"That PDF has {len(pdf)} page(s), so page {page} does not exist.")
        image = pdf[page - 1].render(scale=2).to_pil()
    else:
        try:
            image = ImageOps.exif_transpose(Image.open(io.BytesIO(data)))
        except Exception as error:
            raise AppError("That file is not an image or PDF this app can read.") from error

    # Put transparent images on white, because JPEG has no transparency.
    image = image.convert("RGBA")
    background = Image.new("RGBA", image.size, "white")
    image = Image.alpha_composite(background, image).convert("RGB")
    image.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE))

    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=90)
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode()


# --- The conversation ---------------------------------------------------------

def ask(data, question, page=1, thinking=True):
    """Ask one question about one image or PDF page."""
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": question},
                {"type": "image_url", "image_url": {"url": file_to_data_url(data, page)}},
            ],
        },
    ]
    return run_chat(messages, TOOLS, TOOL_FUNCTIONS, thinking)


def run_chat(messages, tools=None, tool_functions=None, thinking=True):
    """Talk to the model, running any tools it asks for, until it answers.

    This knows nothing about images, so other programs can reuse it with their
    own messages and tools. Returns the answer, the tool calls and the cost.
    """
    messages = list(messages)
    api_key = os.environ.get("NEBIUS_API_KEY")
    if not api_key:
        raise AppError("NEBIUS_API_KEY is not set. See the README.")

    client = OpenAI(api_key=api_key, base_url=BASE_URL)
    options = {"tools": tools} if tools else {}
    if not thinking:
        # NVIDIA's switch for this model. Checked on Token Factory on 2026-12-26.
        options["extra_body"] = {"chat_template_kwargs": {"enable_thinking": False}}

    tool_calls = []
    usage = {"input_tokens": 0, "cached_tokens": 0, "output_tokens": 0}

    for _ in range(MAX_ROUNDS):
        response = client.chat.completions.create(
            model=MODEL,
            messages=messages,
            max_tokens=MAX_OUTPUT_TOKENS,
            temperature=0.6,  # NVIDIA's suggestion for images
            top_p=0.95,
            **options,
        )
        add_usage(usage, response.usage)
        choice = response.choices[0]
        message = choice.message

        if not message.tool_calls:
            answer = (message.content or "").strip()
            if choice.finish_reason == "length":
                answer += "\n\n[Cut off: the reply reached MAX_OUTPUT_TOKENS.]"
            return {
                "answer": answer.strip() or "The model returned an empty answer.",
                "tool_calls": tool_calls,
                "usage": usage,
                "cost_usd": cost(usage),
            }

        # Repeat the model's request, then add one result for each tool call.
        messages.append(
            {
                "role": "assistant",
                "content": message.content or "",
                "tool_calls": [
                    {
                        "id": call.id,
                        "type": "function",
                        "function": {
                            "name": call.function.name,
                            "arguments": call.function.arguments,
                        },
                    }
                    for call in message.tool_calls
                ],
            }
        )
        for call in message.tool_calls:
            result = run_tool(tool_functions or {}, call.function.name, call.function.arguments)
            tool_calls.append(
                {
                    "name": call.function.name,
                    "arguments": call.function.arguments,
                    "result": result,
                }
            )
            messages.append(
                {"role": "tool", "tool_call_id": call.id, "content": json.dumps(result)}
            )

    raise AppError(f"The model was still asking for tools after {MAX_ROUNDS} rounds.")


def add_usage(total, usage):
    if usage is None:
        return
    details = getattr(usage, "prompt_tokens_details", None)
    total["input_tokens"] += usage.prompt_tokens
    total["cached_tokens"] += getattr(details, "cached_tokens", None) or 0
    total["output_tokens"] += usage.completion_tokens


def cost(usage):
    """Estimated US dollars, from the token counts the API reported."""
    fresh = usage["input_tokens"] - usage["cached_tokens"]
    return (
        fresh * PRICE_INPUT
        + usage["cached_tokens"] * PRICE_CACHED_INPUT
        + usage["output_tokens"] * PRICE_OUTPUT
    ) / 1_000_000
