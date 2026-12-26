"""The web page. Run `python app.py`, then open http://127.0.0.1:5000"""
import openai
from flask import Flask, jsonify, render_template, request, send_from_directory

import nemotron

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 20 * 1024 * 1024  # 20 MB uploads


@app.get("/")
def index():
    return render_template("index.html", model=nemotron.MODEL)


@app.get("/samples/<path:name>")
def sample(name):
    return send_from_directory("samples", name)


@app.post("/ask")
def ask():
    upload = request.files.get("file")
    question = request.form.get("question", "").strip()
    if not upload or not question:
        return jsonify(error="Choose a file and type a question."), 400
    try:
        return jsonify(
            nemotron.ask(
                upload.read(),
                question,
                page=request.form.get("page", 1, type=int),
                thinking=request.form.get("thinking") == "on",
            )
        )
    except nemotron.AppError as error:
        return jsonify(error=str(error)), 400
    except openai.AuthenticationError:
        return jsonify(error="Token Factory rejected the API key. Check NEBIUS_API_KEY."), 502
    except openai.APIStatusError as error:
        return jsonify(error=f"Token Factory error {error.status_code}: {error.message}"), 502
    except openai.APIConnectionError:
        return jsonify(error="Could not reach Token Factory. Check your connection."), 502


@app.errorhandler(413)
def too_large(_):
    return jsonify(error="That file is over the 20 MB limit."), 413


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000)
