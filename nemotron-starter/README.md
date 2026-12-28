# Starter app for Nemotron

A small web app that asks NVIDIA Nemotron 3.5 Super VL, on Nebius Token Factory, about an image or a PDF page. It has one example
tool. You need Python 3.10 or newer, and an API key from [tokenfactory.nebius.com](https://tokenfactory.nebius.com).

Windows (PowerShell):

```powershell
cd nemotron-starter
py -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
copy .env.example .env
notepad .env
.venv\Scripts\python app.py
```

Linux, WSL2 or macOS:

```sh
cd nemotron-starter
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cp .env.example .env
nano .env
.venv/bin/python app.py
```

Paste the key after `NEBIUS_API_KEY=` in `.env`. Then open <http://127.0.0.1:5000>, click
**Use the sample receipt** and click **Ask**. The receipt is made up, and its total is wrong on purpose:
the items add up to 31.25, and it says 33.25. A question about it cost about $0.0007 on 2026-12-26.
